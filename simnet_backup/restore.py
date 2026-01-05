"""
SIMNET Backup Agent - Restore Operations Module

This module implements restore functionality including full restore,
point-in-time recovery, and disaster recovery capabilities.
"""

import os
import json
import shutil
import logging
import subprocess
import tempfile
from datetime import datetime
from typing import Optional, List, Dict, Any, Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from .config import BackupConfig
from .backup import BackupMetadata, BackupManager, BackupType
from .libvirt_manager import LibvirtManager

logger = logging.getLogger(__name__)

# Try to import libvirt
try:
    import libvirt
    LIBVIRT_AVAILABLE = True
except ImportError:
    LIBVIRT_AVAILABLE = False


class RestoreStatus(Enum):
    """Restore status enumeration."""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RestoreMode(Enum):
    """Restore mode enumeration."""
    IN_PLACE = "in_place"       # Restore to original location
    NEW_VM = "new_vm"           # Create new VM from backup
    ALTERNATE = "alternate"     # Restore to alternate location


@dataclass
class RestoreResult:
    """Result of a restore operation."""
    restore_id: str
    backup_id: str
    domain_name: str
    status: str
    started_at: str
    completed_at: Optional[str]
    restored_disks: List[Dict[str, Any]]
    error_message: Optional[str] = None
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            'restore_id': self.restore_id,
            'backup_id': self.backup_id,
            'domain_name': self.domain_name,
            'status': self.status,
            'started_at': self.started_at,
            'completed_at': self.completed_at,
            'restored_disks': self.restored_disks,
            'error_message': self.error_message,
        }


class RestoreJob:
    """
    Manages a single restore job.
    
    This class orchestrates the restore process, including
    reconstructing disk images from backup chains.
    """
    
    def __init__(
        self,
        config: BackupConfig,
        libvirt_mgr: LibvirtManager,
        backup_manager: BackupManager,
        backup_id: str,
        mode: RestoreMode = RestoreMode.IN_PLACE,
        target_domain_name: Optional[str] = None,
        target_paths: Optional[Dict[str, str]] = None,
        progress_callback: Optional[Callable[[float, str], None]] = None
    ):
        """
        Initialize a restore job.
        
        Args:
            config: Backup configuration
            libvirt_mgr: LibvirtManager instance
            backup_manager: BackupManager instance
            backup_id: ID of the backup to restore
            mode: Restore mode
            target_domain_name: Name for new VM (if mode is NEW_VM)
            target_paths: Custom paths for restored disks
            progress_callback: Callback for progress updates
        """
        self.config = config
        self.libvirt_mgr = libvirt_mgr
        self.backup_manager = backup_manager
        self.backup_id = backup_id
        self.mode = mode
        self.target_domain_name = target_domain_name
        self.target_paths = target_paths or {}
        self.progress_callback = progress_callback
        
        self.restore_id = f"restore-{backup_id[:8]}-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}"
        self._cancelled = False
    
    def _report_progress(self, progress: float, message: str):
        """Report progress to callback if available."""
        if self.progress_callback:
            self.progress_callback(progress, message)
        logger.info(f"Restore progress: {progress:.1f}% - {message}")
    
    def _get_backup_chain(self) -> List[BackupMetadata]:
        """Get the full backup chain for restore."""
        return self.backup_manager.get_backup_chain(self.backup_id)
    
    def _reconstruct_disk(
        self,
        disk_target: str,
        backup_chain: List[BackupMetadata],
        output_path: str
    ) -> int:
        """
        Reconstruct a disk image from backup chain.
        
        Args:
            disk_target: Target disk name (e.g., 'vda')
            backup_chain: List of backups from oldest to newest
            output_path: Path for reconstructed image
            
        Returns:
            Size of reconstructed image in bytes
        """
        if not backup_chain:
            raise ValueError("Empty backup chain")
        
        # Find the full backup (first in chain)
        full_backup = backup_chain[0]
        if full_backup.backup_type != BackupType.FULL.value:
            raise ValueError("Backup chain must start with a full backup")
        
        # Get the full backup disk
        full_disk = next(
            (d for d in full_backup.disks if d['target'] == disk_target),
            None
        )
        if not full_disk:
            raise ValueError(f"Disk {disk_target} not found in full backup")
        
        # Copy full backup as base
        self._report_progress(10, f"Copying full backup for {disk_target}")
        shutil.copy2(full_disk['backup_path'], output_path)
        
        # Apply incremental backups
        total_incrementals = len(backup_chain) - 1
        for i, backup in enumerate(backup_chain[1:], 1):
            if self._cancelled:
                raise RuntimeError("Restore cancelled")
            
            inc_disk = next(
                (d for d in backup.disks if d['target'] == disk_target),
                None
            )
            if not inc_disk:
                continue
            
            progress = 10 + (i / total_incrementals) * 80 if total_incrementals > 0 else 90
            self._report_progress(
                progress,
                f"Applying incremental {i}/{total_incrementals} for {disk_target}"
            )
            
            # Apply incremental backup
            self._apply_incremental(output_path, inc_disk['backup_path'])
        
        return os.path.getsize(output_path)
    
    def _apply_incremental(self, base_path: str, incremental_path: str):
        """
        Apply an incremental backup to a base image.
        
        Args:
            base_path: Path to base image
            incremental_path: Path to incremental backup
        """
        # Use qemu-img to rebase/commit the incremental
        # For sparse incremental backups, we need to apply the changes
        
        # Create a temporary overlay
        with tempfile.NamedTemporaryFile(suffix='.qcow2', delete=False) as tmp:
            tmp_path = tmp.name
        
        try:
            # Create overlay with incremental as backing
            subprocess.run(
                [
                    'qemu-img', 'create',
                    '-f', 'qcow2',
                    '-b', base_path,
                    '-F', 'qcow2',
                    tmp_path
                ],
                check=True,
                capture_output=True
            )
            
            # Copy incremental data into overlay
            # This is a simplified approach - in production, you'd use
            # the extent information from the backup metadata
            with open(incremental_path, 'rb') as inc_file:
                with open(tmp_path, 'r+b') as out_file:
                    # Read extent map from backup metadata if available
                    # For now, do a simple block-by-block copy
                    block_size = self.config.block_size
                    offset = 0
                    
                    while True:
                        data = inc_file.read(block_size)
                        if not data:
                            break
                        
                        # Only write non-zero blocks
                        if data != b'\x00' * len(data):
                            out_file.seek(offset)
                            out_file.write(data)
                        
                        offset += len(data)
            
            # Commit the overlay back to base
            subprocess.run(
                ['qemu-img', 'commit', '-f', 'qcow2', tmp_path],
                check=True,
                capture_output=True
            )
        finally:
            # Clean up temporary file
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
    
    def _verify_checksum(self, file_path: str, expected_checksum: str) -> bool:
        """Verify file checksum."""
        import hashlib
        
        sha256 = hashlib.sha256()
        with open(file_path, 'rb') as f:
            for chunk in iter(lambda: f.read(8192), b''):
                sha256.update(chunk)
        
        return sha256.hexdigest() == expected_checksum
    
    def _shutdown_domain(self, domain):
        """Safely shutdown a domain."""
        if domain.isActive():
            logger.info(f"Shutting down domain {domain.name()}")
            domain.shutdown()
            
            # Wait for shutdown (with timeout)
            import time
            timeout = 120
            start = time.time()
            
            while domain.isActive() and (time.time() - start) < timeout:
                time.sleep(2)
            
            if domain.isActive():
                logger.warning("Domain did not shutdown gracefully, forcing off")
                domain.destroy()
    
    def _create_new_domain(
        self,
        original_domain,
        new_name: str,
        disk_paths: Dict[str, str]
    ):
        """
        Create a new domain based on original with new disk paths.
        
        Args:
            original_domain: Original libvirt domain
            new_name: Name for new domain
            disk_paths: Mapping of disk targets to new paths
        """
        from xml.etree import ElementTree as ET
        
        # Get original XML
        xml_desc = original_domain.XMLDesc()
        root = ET.fromstring(xml_desc)
        
        # Update name
        name_elem = root.find('name')
        if name_elem is not None:
            name_elem.text = new_name
        
        # Remove UUID (libvirt will generate new one)
        uuid_elem = root.find('uuid')
        if uuid_elem is not None:
            root.remove(uuid_elem)
        
        # Update disk paths
        for disk in root.findall(".//disk"):
            target = disk.find('target')
            source = disk.find('source')
            
            if target is not None and source is not None:
                dev = target.get('dev')
                if dev in disk_paths:
                    disk_type = disk.get('type')
                    if disk_type == 'file':
                        source.set('file', disk_paths[dev])
                    elif disk_type == 'block':
                        source.set('dev', disk_paths[dev])
        
        # Define new domain
        new_xml = ET.tostring(root, encoding='unicode')
        self.libvirt_mgr.conn.defineXML(new_xml)
        
        logger.info(f"Created new domain: {new_name}")
    
    def run(self) -> RestoreResult:
        """
        Execute the restore job.
        
        Returns:
            RestoreResult with restore information
        """
        result = RestoreResult(
            restore_id=self.restore_id,
            backup_id=self.backup_id,
            domain_name='',
            status=RestoreStatus.RUNNING.value,
            started_at=datetime.utcnow().isoformat(),
            completed_at=None,
            restored_disks=[],
        )
        
        try:
            self._report_progress(0, "Starting restore")
            
            # Get backup chain
            backup_chain = self._get_backup_chain()
            if not backup_chain:
                raise ValueError(f"No backup chain found for {self.backup_id}")
            
            # Get target backup metadata
            target_backup = backup_chain[-1]
            result.domain_name = target_backup.domain_name
            
            self._report_progress(5, f"Restoring from backup chain with {len(backup_chain)} backup(s)")
            
            # Get domain
            domain = None
            if self.mode == RestoreMode.IN_PLACE:
                domain = self.libvirt_mgr.get_domain(target_backup.domain_name)
                self._shutdown_domain(domain)
            
            # Determine output paths
            output_paths = {}
            for disk in target_backup.disks:
                target = disk['target']
                
                if target in self.target_paths:
                    output_paths[target] = self.target_paths[target]
                elif self.mode == RestoreMode.IN_PLACE:
                    output_paths[target] = disk['source_path']
                else:
                    # Generate new path for new VM
                    base_dir = os.path.dirname(disk['source_path'])
                    new_name = self.target_domain_name or f"{target_backup.domain_name}-restored"
                    output_paths[target] = os.path.join(base_dir, f"{new_name}-{target}.qcow2")
            
            # Reconstruct each disk
            restored_disks = []
            total_disks = len(target_backup.disks)
            
            for i, disk in enumerate(target_backup.disks):
                if self._cancelled:
                    raise RuntimeError("Restore cancelled")
                
                target = disk['target']
                output_path = output_paths[target]
                
                self._report_progress(
                    10 + (i / total_disks) * 80,
                    f"Reconstructing disk {target}"
                )
                
                # Create output directory if needed
                Path(os.path.dirname(output_path)).mkdir(parents=True, exist_ok=True)
                
                # Reconstruct disk
                size = self._reconstruct_disk(target, backup_chain, output_path)
                
                restored_disks.append({
                    'target': target,
                    'path': output_path,
                    'size_bytes': size,
                })
            
            result.restored_disks = restored_disks
            
            # Handle domain creation/update
            if self.mode == RestoreMode.NEW_VM:
                self._report_progress(95, "Creating new VM")
                original_domain = self.libvirt_mgr.get_domain(target_backup.domain_name)
                new_name = self.target_domain_name or f"{target_backup.domain_name}-restored"
                self._create_new_domain(original_domain, new_name, output_paths)
                result.domain_name = new_name
            
            self._report_progress(100, "Restore completed successfully")
            
            result.status = RestoreStatus.COMPLETED.value
            result.completed_at = datetime.utcnow().isoformat()
            
            return result
            
        except Exception as e:
            logger.error(f"Restore failed: {e}")
            result.status = RestoreStatus.FAILED.value
            result.error_message = str(e)
            result.completed_at = datetime.utcnow().isoformat()
            raise
    
    def cancel(self):
        """Cancel the restore job."""
        self._cancelled = True
        logger.info(f"Restore job {self.restore_id} cancelled")


class DisasterRecoveryManager:
    """
    Manages disaster recovery operations.
    
    This class provides functionality for:
    - Replicating backups to remote sites
    - Failover to DR site
    - Failback to primary site
    """
    
    def __init__(
        self,
        config: BackupConfig,
        libvirt_mgr: LibvirtManager,
        backup_manager: BackupManager
    ):
        """
        Initialize DisasterRecoveryManager.
        
        Args:
            config: Backup configuration
            libvirt_mgr: LibvirtManager instance
            backup_manager: BackupManager instance
        """
        self.config = config
        self.libvirt_mgr = libvirt_mgr
        self.backup_manager = backup_manager
    
    def replicate_backup(
        self,
        backup_id: str,
        remote_host: str,
        remote_path: str,
        ssh_key: Optional[str] = None,
        progress_callback: Optional[Callable[[float, str], None]] = None
    ) -> bool:
        """
        Replicate a backup to a remote site.
        
        Args:
            backup_id: ID of backup to replicate
            remote_host: Remote host address
            remote_path: Path on remote host
            ssh_key: Optional SSH key path
            progress_callback: Progress callback
            
        Returns:
            True if replication successful
        """
        backup = self.backup_manager.get_backup(backup_id)
        if not backup:
            raise ValueError(f"Backup {backup_id} not found")
        
        # Build backup directory path
        backup_dir = os.path.join(
            self.config.backup_base_path,
            backup.domain_uuid,
            backup_id
        )
        
        # Build rsync command
        rsync_cmd = ['rsync', '-avz', '--progress']
        
        if ssh_key:
            rsync_cmd.extend(['-e', f'ssh -i {ssh_key}'])
        
        rsync_cmd.extend([
            f'{backup_dir}/',
            f'{remote_host}:{remote_path}/{backup.domain_uuid}/{backup_id}/'
        ])
        
        try:
            process = subprocess.Popen(
                rsync_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True
            )
            
            # Monitor progress
            while True:
                line = process.stdout.readline()
                if not line and process.poll() is not None:
                    break
                
                if progress_callback and '%' in line:
                    # Parse rsync progress
                    try:
                        percent = int(line.split('%')[0].split()[-1])
                        progress_callback(percent, f"Replicating: {line.strip()}")
                    except (ValueError, IndexError):
                        pass
            
            if process.returncode != 0:
                stderr = process.stderr.read()
                raise RuntimeError(f"Replication failed: {stderr}")
            
            logger.info(f"Successfully replicated backup {backup_id} to {remote_host}")
            return True
            
        except Exception as e:
            logger.error(f"Replication failed: {e}")
            raise
    
    def failover(
        self,
        domain_name: str,
        backup_id: str,
        dr_libvirt_uri: str,
        progress_callback: Optional[Callable[[float, str], None]] = None
    ) -> RestoreResult:
        """
        Perform failover to DR site.
        
        Args:
            domain_name: Name of domain to failover
            backup_id: Backup ID to restore from
            dr_libvirt_uri: Libvirt URI for DR site
            progress_callback: Progress callback
            
        Returns:
            RestoreResult from the failover
        """
        # Connect to DR site
        dr_libvirt = LibvirtManager(dr_libvirt_uri)
        
        # Create restore job on DR site
        dr_backup_manager = BackupManager(self.config)
        dr_backup_manager.libvirt_mgr = dr_libvirt
        
        restore_job = RestoreJob(
            config=self.config,
            libvirt_mgr=dr_libvirt,
            backup_manager=dr_backup_manager,
            backup_id=backup_id,
            mode=RestoreMode.NEW_VM,
            target_domain_name=f"{domain_name}-dr",
            progress_callback=progress_callback
        )
        
        result = restore_job.run()
        
        # Start the restored VM
        if result.status == RestoreStatus.COMPLETED.value:
            dr_domain = dr_libvirt.get_domain(result.domain_name)
            dr_domain.create()
            logger.info(f"Failover complete: {result.domain_name} started on DR site")
        
        return result
    
    def failback(
        self,
        domain_name: str,
        dr_libvirt_uri: str,
        progress_callback: Optional[Callable[[float, str], None]] = None
    ) -> bool:
        """
        Perform failback from DR site to primary.
        
        Args:
            domain_name: Name of domain to failback
            dr_libvirt_uri: Libvirt URI for DR site
            progress_callback: Progress callback
            
        Returns:
            True if failback successful
        """
        # This would involve:
        # 1. Creating a backup of the DR VM
        # 2. Replicating to primary site
        # 3. Restoring on primary site
        # 4. Shutting down DR VM
        
        # Implementation depends on specific DR requirements
        raise NotImplementedError("Failback not yet implemented")
    
    def verify_dr_readiness(
        self,
        domain_name: str,
        dr_libvirt_uri: str
    ) -> Dict[str, Any]:
        """
        Verify DR readiness for a domain.
        
        Args:
            domain_name: Name of domain to verify
            dr_libvirt_uri: Libvirt URI for DR site
            
        Returns:
            Dictionary with readiness status
        """
        result = {
            'domain_name': domain_name,
            'ready': False,
            'latest_backup': None,
            'replicated_backups': [],
            'issues': [],
        }
        
        # Check for backups
        backups = self.backup_manager.list_backups(domain_name)
        if not backups:
            result['issues'].append("No backups found")
            return result
        
        result['latest_backup'] = backups[0].to_dict()
        
        # Check DR site connectivity
        try:
            dr_libvirt = LibvirtManager(dr_libvirt_uri)
            dr_libvirt.conn  # Test connection
            dr_libvirt.close()
        except Exception as e:
            result['issues'].append(f"Cannot connect to DR site: {e}")
            return result
        
        # Check for replicated backups
        # This would check the remote backup storage
        # Implementation depends on storage backend
        
        if not result['issues']:
            result['ready'] = True
        
        return result


class RestoreManager:
    """
    High-level restore management interface.
    """
    
    def __init__(self, config: BackupConfig):
        """
        Initialize RestoreManager.
        
        Args:
            config: Backup configuration
        """
        self.config = config
        self.libvirt_mgr = LibvirtManager(config.libvirt_uri)
        self.backup_manager = BackupManager(config)
        self._active_jobs: Dict[str, RestoreJob] = {}
    
    def restore_backup(
        self,
        backup_id: str,
        mode: RestoreMode = RestoreMode.IN_PLACE,
        target_domain_name: Optional[str] = None,
        target_paths: Optional[Dict[str, str]] = None,
        progress_callback: Optional[Callable[[float, str], None]] = None
    ) -> RestoreResult:
        """
        Restore a backup.
        
        Args:
            backup_id: ID of backup to restore
            mode: Restore mode
            target_domain_name: Name for new VM
            target_paths: Custom paths for disks
            progress_callback: Progress callback
            
        Returns:
            RestoreResult with restore information
        """
        job = RestoreJob(
            config=self.config,
            libvirt_mgr=self.libvirt_mgr,
            backup_manager=self.backup_manager,
            backup_id=backup_id,
            mode=mode,
            target_domain_name=target_domain_name,
            target_paths=target_paths,
            progress_callback=progress_callback
        )
        
        self._active_jobs[job.restore_id] = job
        
        try:
            return job.run()
        finally:
            del self._active_jobs[job.restore_id]
    
    def cancel_restore(self, restore_id: str):
        """Cancel an active restore job."""
        if restore_id in self._active_jobs:
            self._active_jobs[restore_id].cancel()
        else:
            raise ValueError(f"No active restore job with ID {restore_id}")
