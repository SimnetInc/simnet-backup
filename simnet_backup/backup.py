"""
SIMNET Backup Agent - Backup Operations Module

This module implements the core backup functionality using libvirt's
incremental backup API with dirty bitmaps.
"""

import os
import json
import time
import uuid
import hashlib
import logging
from datetime import datetime
from typing import Optional, List, Dict, Any, Callable
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path

from .config import BackupConfig
from .libvirt_manager import LibvirtManager

logger = logging.getLogger(__name__)

# Try to import nbd for data transfer
try:
    import nbd
    NBD_AVAILABLE = True
except ImportError:
    NBD_AVAILABLE = False
    logger.warning("nbd module not available")

# Try to import libvirt
try:
    import libvirt
    LIBVIRT_AVAILABLE = True
except ImportError:
    LIBVIRT_AVAILABLE = False


class BackupType(Enum):
    """Backup type enumeration."""
    FULL = "full"
    INCREMENTAL = "incremental"
    DIFFERENTIAL = "differential"


class BackupStatus(Enum):
    """Backup status enumeration."""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class DiskBackupInfo:
    """Information about a backed up disk."""
    target: str
    source_path: str
    backup_path: str
    size_bytes: int
    checksum: Optional[str] = None
    bitmap_name: Optional[str] = None


@dataclass
class BackupMetadata:
    """Metadata for a backup."""
    backup_id: str
    domain_name: str
    domain_uuid: str
    backup_type: str
    parent_backup_id: Optional[str]
    checkpoint_name: Optional[str]
    created_at: str
    completed_at: Optional[str]
    status: str
    disks: List[Dict[str, Any]] = field(default_factory=list)
    total_size_bytes: int = 0
    compressed_size_bytes: int = 0
    error_message: Optional[str] = None
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return asdict(self)
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'BackupMetadata':
        """Create from dictionary."""
        return cls(**data)
    
    def save(self, path: str):
        """Save metadata to file."""
        with open(path, 'w') as f:
            json.dump(self.to_dict(), f, indent=2)
    
    @classmethod
    def load(cls, path: str) -> 'BackupMetadata':
        """Load metadata from file."""
        with open(path, 'r') as f:
            return cls.from_dict(json.load(f))


class BackupJob:
    """
    Manages a single backup job.
    
    This class orchestrates the backup process for a single VM,
    handling checkpoint creation, NBD server management, and data transfer.
    """
    
    def __init__(
        self,
        config: BackupConfig,
        libvirt_mgr: LibvirtManager,
        domain_name: str,
        backup_type: BackupType = BackupType.FULL,
        parent_backup_id: Optional[str] = None,
        disks: Optional[List[str]] = None,
        progress_callback: Optional[Callable[[float, str], None]] = None
    ):
        """
        Initialize a backup job.
        
        Args:
            config: Backup configuration
            libvirt_mgr: LibvirtManager instance
            domain_name: Name of the domain to backup
            backup_type: Type of backup (full, incremental, differential)
            parent_backup_id: ID of the parent backup (for incremental/differential)
            disks: List of disk targets to backup (None = all disks)
            progress_callback: Callback function for progress updates
        """
        self.config = config
        self.libvirt_mgr = libvirt_mgr
        self.domain_name = domain_name
        self.backup_type = backup_type
        self.parent_backup_id = parent_backup_id
        self.disks_to_backup = disks
        self.progress_callback = progress_callback
        
        self.backup_id = str(uuid.uuid4())
        self.checkpoint_name = f"{config.bitmap_name_prefix}-{self.backup_id[:8]}"
        self.metadata: Optional[BackupMetadata] = None
        self._cancelled = False
    
    def _report_progress(self, progress: float, message: str):
        """Report progress to callback if available."""
        if self.progress_callback:
            self.progress_callback(progress, message)
        logger.info(f"Backup progress: {progress:.1f}% - {message}")
    
    def _get_backup_path(self) -> str:
        """Get the backup directory path."""
        domain = self.libvirt_mgr.get_domain(self.domain_name)
        domain_uuid = domain.UUIDString()
        
        backup_dir = os.path.join(
            self.config.backup_base_path,
            domain_uuid,
            self.backup_id
        )
        Path(backup_dir).mkdir(parents=True, exist_ok=True)
        return backup_dir
    
    def _get_scratch_path(self, disk_target: str) -> str:
        """Get the scratch file path for a disk."""
        scratch_dir = os.path.join(
            self.config.temp_scratch_path,
            self.backup_id
        )
        Path(scratch_dir).mkdir(parents=True, exist_ok=True)
        return os.path.join(scratch_dir, f"{disk_target}.scratch")
    
    def _get_nbd_socket_path(self) -> str:
        """Get the NBD socket path for this backup."""
        return os.path.join(
            self.config.nbd_socket_path,
            f"backup-{self.backup_id}.sock"
        )
    
    def _create_checkpoint_xml(self, domain, disks: List[Dict[str, Any]]) -> str:
        """
        Create checkpoint XML for the backup.
        
        Args:
            domain: The libvirt domain object
            disks: List of disk information dictionaries
            
        Returns:
            Checkpoint XML string
        """
        disk_elements = []
        for disk in disks:
            target = disk['target']
            disk_elements.append(
                f'    <disk name="{target}" checkpoint="bitmap"/>'
            )
        
        checkpoint_xml = f"""<domaincheckpoint>
  <name>{self.checkpoint_name}</name>
  <description>SIMNET Backup checkpoint for {self.backup_id}</description>
  <disks>
{chr(10).join(disk_elements)}
  </disks>
</domaincheckpoint>"""
        
        return checkpoint_xml
    
    def _create_backup_xml(
        self,
        domain,
        disks: List[Dict[str, Any]],
        backup_dir: str,
        incremental_checkpoint: Optional[str] = None
    ) -> str:
        """
        Create backup XML for virDomainBackupBegin.
        
        Args:
            domain: The libvirt domain object
            disks: List of disk information dictionaries
            backup_dir: Directory to store backup files
            incremental_checkpoint: Name of checkpoint for incremental backup
            
        Returns:
            Backup XML string
        """
        # Use pull mode for more control over data transfer
        mode = "pull"
        nbd_socket = self._get_nbd_socket_path()
        
        disk_elements = []
        for disk in disks:
            target = disk['target']
            scratch_path = self._get_scratch_path(target)
            
            disk_elements.append(f"""    <disk name="{target}" type="file">
      <scratch file="{scratch_path}"/>
    </disk>""")
        
        incremental_element = ""
        if incremental_checkpoint:
            incremental_element = f"  <incremental>{incremental_checkpoint}</incremental>\n"
        
        backup_xml = f"""<domainbackup mode="{mode}">
{incremental_element}  <server transport="unix" socket="{nbd_socket}"/>
  <disks>
{chr(10).join(disk_elements)}
  </disks>
</domainbackup>"""
        
        return backup_xml
    
    def _calculate_checksum(self, file_path: str) -> str:
        """Calculate SHA256 checksum of a file."""
        sha256 = hashlib.sha256()
        with open(file_path, 'rb') as f:
            for chunk in iter(lambda: f.read(8192), b''):
                sha256.update(chunk)
        return sha256.hexdigest()
    
    def _transfer_data_nbd(
        self,
        nbd_socket: str,
        export_name: str,
        output_path: str,
        bitmap_name: Optional[str] = None
    ) -> int:
        """
        Transfer data from NBD server to file.
        
        Args:
            nbd_socket: Path to NBD Unix socket
            export_name: NBD export name (usually disk target)
            output_path: Path to output file
            bitmap_name: Name of dirty bitmap for incremental backup
            
        Returns:
            Number of bytes transferred
        """
        if not NBD_AVAILABLE:
            raise RuntimeError("nbd module not available for data transfer")
        
        bytes_transferred = 0
        block_size = self.config.block_size
        
        # Connect to NBD server
        h = nbd.NBD()
        h.set_uri_defaults(f"nbd+unix:///{export_name}?socket={nbd_socket}")
        h.connect_uri(f"nbd+unix:///{export_name}?socket={nbd_socket}")
        
        try:
            size = h.get_size()
            
            # If bitmap specified, get dirty extents
            if bitmap_name:
                # Query dirty extents from bitmap
                extents = self._get_dirty_extents(h, bitmap_name, size)
            else:
                # Full backup - create single extent for entire disk
                extents = [(0, size)]
            
            with open(output_path, 'wb') as f:
                total_extents = len(extents)
                for i, (offset, length) in enumerate(extents):
                    if self._cancelled:
                        raise RuntimeError("Backup cancelled")
                    
                    # Read and write in blocks
                    remaining = length
                    current_offset = offset
                    
                    while remaining > 0:
                        chunk_size = min(block_size, remaining)
                        data = h.pread(chunk_size, current_offset)
                        
                        # Seek to correct position and write
                        f.seek(current_offset)
                        f.write(data)
                        
                        bytes_transferred += chunk_size
                        current_offset += chunk_size
                        remaining -= chunk_size
                    
                    # Report progress
                    progress = ((i + 1) / total_extents) * 100
                    self._report_progress(
                        progress,
                        f"Transferred {bytes_transferred / (1024*1024):.1f} MB"
                    )
        finally:
            h.shutdown()
        
        return bytes_transferred
    
    def _get_dirty_extents(
        self,
        nbd_handle,
        bitmap_name: str,
        size: int
    ) -> List[tuple]:
        """
        Get dirty extents from NBD server using bitmap.
        
        Args:
            nbd_handle: NBD handle
            bitmap_name: Name of the dirty bitmap
            size: Total size of the disk
            
        Returns:
            List of (offset, length) tuples for dirty extents
        """
        extents = []
        
        # Request metadata context for dirty bitmap
        meta_context = f"qemu:dirty-bitmap:{bitmap_name}"
        
        def extent_callback(metacontext, offset, entries, error):
            if error:
                return
            for entry in entries:
                if entry['flags'] & 1:  # Dirty flag
                    extents.append((entry['offset'], entry['length']))
        
        # Query block status
        try:
            nbd_handle.block_status(size, 0, extent_callback)
        except Exception as e:
            logger.warning(f"Failed to query dirty extents: {e}")
            # Fall back to full disk
            return [(0, size)]
        
        return extents if extents else [(0, size)]
    
    def run(self) -> BackupMetadata:
        """
        Execute the backup job.
        
        Returns:
            BackupMetadata with backup information
        """
        domain = self.libvirt_mgr.get_domain(self.domain_name)
        domain_uuid = domain.UUIDString()
        
        # Initialize metadata
        self.metadata = BackupMetadata(
            backup_id=self.backup_id,
            domain_name=self.domain_name,
            domain_uuid=domain_uuid,
            backup_type=self.backup_type.value,
            parent_backup_id=self.parent_backup_id,
            checkpoint_name=self.checkpoint_name,
            created_at=datetime.utcnow().isoformat(),
            completed_at=None,
            status=BackupStatus.RUNNING.value,
        )
        
        backup_dir = self._get_backup_path()
        
        try:
            self._report_progress(0, "Starting backup")
            
            # Get disk information
            all_disks = self.libvirt_mgr.get_domain_disks(domain)
            
            # Filter disks if specific ones requested
            if self.disks_to_backup:
                disks = [d for d in all_disks if d['target'] in self.disks_to_backup]
            else:
                disks = [d for d in all_disks if d.get('driver_type') in ('qcow2', 'raw')]
            
            if not disks:
                raise RuntimeError("No eligible disks found for backup")
            
            self._report_progress(5, f"Found {len(disks)} disk(s) to backup")
            
            # Determine incremental checkpoint if needed
            incremental_checkpoint = None
            if self.backup_type in (BackupType.INCREMENTAL, BackupType.DIFFERENTIAL):
                if self.parent_backup_id:
                    # Load parent backup metadata to get checkpoint name
                    parent_meta_path = os.path.join(
                        self.config.backup_base_path,
                        domain_uuid,
                        self.parent_backup_id,
                        "metadata.json"
                    )
                    if os.path.exists(parent_meta_path):
                        parent_meta = BackupMetadata.load(parent_meta_path)
                        incremental_checkpoint = parent_meta.checkpoint_name
            
            # Create checkpoint XML
            checkpoint_xml = self._create_checkpoint_xml(domain, disks)
            
            # Create backup XML
            backup_xml = self._create_backup_xml(
                domain, disks, backup_dir, incremental_checkpoint
            )
            
            self._report_progress(10, "Starting backup job")
            
            # Start the backup using libvirt API
            if LIBVIRT_AVAILABLE and self.libvirt_mgr.is_domain_running(domain):
                # Create checkpoint and start backup atomically
                flags = 0
                if self.backup_type == BackupType.FULL:
                    flags = libvirt.VIR_DOMAIN_BACKUP_BEGIN_REUSE_EXTERNAL
                
                domain.backupBegin(backup_xml, checkpoint_xml, flags)
                
                self._report_progress(15, "Backup job started, transferring data")
                
                # Transfer data from each disk
                nbd_socket = self._get_nbd_socket_path()
                disk_backups = []
                
                for i, disk in enumerate(disks):
                    target = disk['target']
                    output_path = os.path.join(backup_dir, f"{target}.backup")
                    
                    # Get bitmap name for incremental
                    bitmap_name = None
                    if incremental_checkpoint:
                        bitmap_name = incremental_checkpoint
                    
                    # Transfer data
                    bytes_transferred = self._transfer_data_nbd(
                        nbd_socket,
                        target,
                        output_path,
                        bitmap_name
                    )
                    
                    # Calculate checksum
                    checksum = self._calculate_checksum(output_path)
                    
                    disk_backups.append({
                        'target': target,
                        'source_path': disk.get('source', ''),
                        'backup_path': output_path,
                        'size_bytes': bytes_transferred,
                        'checksum': checksum,
                        'bitmap_name': bitmap_name,
                    })
                    
                    progress = 15 + ((i + 1) / len(disks)) * 80
                    self._report_progress(progress, f"Completed backup of {target}")
                
                # End the backup job
                domain.abortJob()
                
                self.metadata.disks = disk_backups
                self.metadata.total_size_bytes = sum(d['size_bytes'] for d in disk_backups)
            else:
                # Offline backup - direct copy
                self._report_progress(15, "Performing offline backup")
                disk_backups = self._perform_offline_backup(domain, disks, backup_dir)
                self.metadata.disks = disk_backups
                self.metadata.total_size_bytes = sum(d['size_bytes'] for d in disk_backups)
            
            self._report_progress(95, "Finalizing backup")
            
            # Save metadata
            self.metadata.status = BackupStatus.COMPLETED.value
            self.metadata.completed_at = datetime.utcnow().isoformat()
            self.metadata.save(os.path.join(backup_dir, "metadata.json"))
            
            # Cleanup scratch files
            self._cleanup_scratch_files()
            
            self._report_progress(100, "Backup completed successfully")
            
            return self.metadata
            
        except Exception as e:
            logger.error(f"Backup failed: {e}")
            self.metadata.status = BackupStatus.FAILED.value
            self.metadata.error_message = str(e)
            self.metadata.completed_at = datetime.utcnow().isoformat()
            self.metadata.save(os.path.join(backup_dir, "metadata.json"))
            raise
    
    def _perform_offline_backup(
        self,
        domain,
        disks: List[Dict[str, Any]],
        backup_dir: str
    ) -> List[Dict[str, Any]]:
        """
        Perform offline backup by copying disk files directly.
        
        Args:
            domain: The libvirt domain object
            disks: List of disk information
            backup_dir: Backup directory path
            
        Returns:
            List of disk backup information
        """
        import shutil
        
        disk_backups = []
        
        for i, disk in enumerate(disks):
            target = disk['target']
            source_path = disk.get('source')
            
            if not source_path or not os.path.exists(source_path):
                logger.warning(f"Skipping disk {target}: source not found")
                continue
            
            output_path = os.path.join(backup_dir, f"{target}.backup")
            
            # Copy the file
            shutil.copy2(source_path, output_path)
            
            # Get size and checksum
            size = os.path.getsize(output_path)
            checksum = self._calculate_checksum(output_path)
            
            disk_backups.append({
                'target': target,
                'source_path': source_path,
                'backup_path': output_path,
                'size_bytes': size,
                'checksum': checksum,
                'bitmap_name': None,
            })
            
            progress = 15 + ((i + 1) / len(disks)) * 80
            self._report_progress(progress, f"Copied {target}")
        
        return disk_backups
    
    def _cleanup_scratch_files(self):
        """Clean up temporary scratch files."""
        scratch_dir = os.path.join(self.config.temp_scratch_path, self.backup_id)
        if os.path.exists(scratch_dir):
            import shutil
            shutil.rmtree(scratch_dir, ignore_errors=True)
    
    def cancel(self):
        """Cancel the backup job."""
        self._cancelled = True
        logger.info(f"Backup job {self.backup_id} cancelled")


class BackupManager:
    """
    High-level backup management interface.
    
    This class provides methods for managing backups, including
    creating, listing, and deleting backups.
    """
    
    def __init__(self, config: BackupConfig):
        """
        Initialize the BackupManager.
        
        Args:
            config: Backup configuration
        """
        self.config = config
        self.libvirt_mgr = LibvirtManager(config.libvirt_uri)
        self._active_jobs: Dict[str, BackupJob] = {}
    
    def create_backup(
        self,
        domain_name: str,
        backup_type: BackupType = BackupType.FULL,
        parent_backup_id: Optional[str] = None,
        disks: Optional[List[str]] = None,
        progress_callback: Optional[Callable[[float, str], None]] = None
    ) -> BackupMetadata:
        """
        Create a backup for a domain.
        
        Args:
            domain_name: Name of the domain to backup
            backup_type: Type of backup
            parent_backup_id: ID of parent backup for incremental
            disks: List of disk targets to backup
            progress_callback: Progress callback function
            
        Returns:
            BackupMetadata with backup information
        """
        job = BackupJob(
            config=self.config,
            libvirt_mgr=self.libvirt_mgr,
            domain_name=domain_name,
            backup_type=backup_type,
            parent_backup_id=parent_backup_id,
            disks=disks,
            progress_callback=progress_callback
        )
        
        self._active_jobs[job.backup_id] = job
        
        try:
            result = job.run()
            return result
        finally:
            del self._active_jobs[job.backup_id]
    
    def list_backups(self, domain_name: Optional[str] = None) -> List[BackupMetadata]:
        """
        List all backups, optionally filtered by domain.
        
        Args:
            domain_name: Optional domain name to filter by
            
        Returns:
            List of BackupMetadata objects
        """
        backups = []
        
        # Iterate through backup directories
        base_path = Path(self.config.backup_base_path)
        if not base_path.exists():
            return backups
        
        for domain_dir in base_path.iterdir():
            if not domain_dir.is_dir():
                continue
            
            for backup_dir in domain_dir.iterdir():
                if not backup_dir.is_dir():
                    continue
                
                metadata_path = backup_dir / "metadata.json"
                if metadata_path.exists():
                    try:
                        metadata = BackupMetadata.load(str(metadata_path))
                        
                        # Filter by domain name if specified
                        if domain_name and metadata.domain_name != domain_name:
                            continue
                        
                        backups.append(metadata)
                    except Exception as e:
                        logger.warning(f"Failed to load metadata from {metadata_path}: {e}")
        
        # Sort by creation time
        backups.sort(key=lambda x: x.created_at, reverse=True)
        
        return backups
    
    def get_backup(self, backup_id: str) -> Optional[BackupMetadata]:
        """
        Get a specific backup by ID.
        
        Args:
            backup_id: The backup ID
            
        Returns:
            BackupMetadata or None if not found
        """
        for backup in self.list_backups():
            if backup.backup_id == backup_id:
                return backup
        return None
    
    def delete_backup(self, backup_id: str):
        """
        Delete a backup.
        
        Args:
            backup_id: The backup ID to delete
        """
        import shutil
        
        backup = self.get_backup(backup_id)
        if not backup:
            raise ValueError(f"Backup {backup_id} not found")
        
        # Check if any other backups depend on this one
        for other in self.list_backups():
            if other.parent_backup_id == backup_id:
                raise ValueError(
                    f"Cannot delete backup {backup_id}: "
                    f"backup {other.backup_id} depends on it"
                )
        
        # Delete the backup directory
        backup_dir = os.path.join(
            self.config.backup_base_path,
            backup.domain_uuid,
            backup_id
        )
        
        if os.path.exists(backup_dir):
            shutil.rmtree(backup_dir)
            logger.info(f"Deleted backup {backup_id}")
        
        # Delete associated checkpoint if exists
        if backup.checkpoint_name:
            try:
                domain = self.libvirt_mgr.get_domain(backup.domain_name)
                self.libvirt_mgr.delete_checkpoint(domain, backup.checkpoint_name)
            except Exception as e:
                logger.warning(f"Failed to delete checkpoint: {e}")
    
    def get_backup_chain(self, backup_id: str) -> List[BackupMetadata]:
        """
        Get the full backup chain for a backup.
        
        Args:
            backup_id: The backup ID
            
        Returns:
            List of BackupMetadata from oldest to newest
        """
        chain = []
        current_id = backup_id
        
        while current_id:
            backup = self.get_backup(current_id)
            if not backup:
                break
            chain.append(backup)
            current_id = backup.parent_backup_id
        
        # Reverse to get oldest first
        chain.reverse()
        return chain
    
    def cancel_backup(self, backup_id: str):
        """
        Cancel an active backup job.
        
        Args:
            backup_id: The backup ID to cancel
        """
        if backup_id in self._active_jobs:
            self._active_jobs[backup_id].cancel()
        else:
            raise ValueError(f"No active backup job with ID {backup_id}")
