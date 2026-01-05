"""
SIMNET Backup Agent - Bitmap Management Module

This module provides utilities for managing QEMU dirty bitmaps,
including creation, deletion, merging, and querying bitmap status.
"""

import os
import json
import logging
import subprocess
from typing import Optional, List, Dict, Any, Tuple
from dataclasses import dataclass
from enum import Enum

logger = logging.getLogger(__name__)


class BitmapStatus(Enum):
    """Bitmap status enumeration."""
    ACTIVE = "active"       # Recording writes
    DISABLED = "disabled"   # Not recording
    FROZEN = "frozen"       # In use by operation
    INCONSISTENT = "inconsistent"  # Corrupted


@dataclass
class BitmapInfo:
    """Information about a dirty bitmap."""
    name: str
    granularity: int
    count: int  # Number of dirty bytes
    recording: bool
    busy: bool
    persistent: bool
    inconsistent: bool
    
    @property
    def status(self) -> BitmapStatus:
        """Get the bitmap status."""
        if self.inconsistent:
            return BitmapStatus.INCONSISTENT
        if self.busy:
            return BitmapStatus.FROZEN
        if not self.recording:
            return BitmapStatus.DISABLED
        return BitmapStatus.ACTIVE
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            'name': self.name,
            'granularity': self.granularity,
            'count': self.count,
            'recording': self.recording,
            'busy': self.busy,
            'persistent': self.persistent,
            'inconsistent': self.inconsistent,
            'status': self.status.value,
        }


class QMPClient:
    """
    QEMU Machine Protocol (QMP) client for bitmap operations.
    
    This class provides methods for interacting with QEMU's QMP interface
    to manage dirty bitmaps directly.
    """
    
    def __init__(self, socket_path: str):
        """
        Initialize QMP client.
        
        Args:
            socket_path: Path to QMP Unix socket
        """
        self.socket_path = socket_path
        self._socket = None
    
    def connect(self):
        """Connect to QMP socket."""
        import socket
        
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._socket.connect(self.socket_path)
        
        # Read greeting
        self._recv()
        
        # Send qmp_capabilities
        self._send({'execute': 'qmp_capabilities'})
        self._recv()
    
    def close(self):
        """Close QMP connection."""
        if self._socket:
            self._socket.close()
            self._socket = None
    
    def _send(self, data: Dict[str, Any]):
        """Send QMP command."""
        msg = json.dumps(data) + '\n'
        self._socket.sendall(msg.encode())
    
    def _recv(self) -> Dict[str, Any]:
        """Receive QMP response."""
        data = b''
        while True:
            chunk = self._socket.recv(4096)
            data += chunk
            if b'\n' in chunk:
                break
        return json.loads(data.decode())
    
    def execute(self, command: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Execute a QMP command.
        
        Args:
            command: QMP command name
            arguments: Command arguments
            
        Returns:
            QMP response
        """
        msg = {'execute': command}
        if arguments:
            msg['arguments'] = arguments
        
        self._send(msg)
        return self._recv()
    
    def query_block(self) -> List[Dict[str, Any]]:
        """Query block devices and their bitmaps."""
        response = self.execute('query-block')
        return response.get('return', [])
    
    def add_bitmap(
        self,
        node: str,
        name: str,
        granularity: int = 65536,
        persistent: bool = True,
        disabled: bool = False
    ) -> Dict[str, Any]:
        """
        Add a dirty bitmap to a block device.
        
        Args:
            node: Block device node name
            name: Bitmap name
            granularity: Bitmap granularity in bytes
            persistent: Whether bitmap should be persistent
            disabled: Whether bitmap should start disabled
            
        Returns:
            QMP response
        """
        return self.execute('block-dirty-bitmap-add', {
            'node': node,
            'name': name,
            'granularity': granularity,
            'persistent': persistent,
            'disabled': disabled,
        })
    
    def remove_bitmap(self, node: str, name: str) -> Dict[str, Any]:
        """
        Remove a dirty bitmap.
        
        Args:
            node: Block device node name
            name: Bitmap name
            
        Returns:
            QMP response
        """
        return self.execute('block-dirty-bitmap-remove', {
            'node': node,
            'name': name,
        })
    
    def clear_bitmap(self, node: str, name: str) -> Dict[str, Any]:
        """
        Clear (reset) a dirty bitmap.
        
        Args:
            node: Block device node name
            name: Bitmap name
            
        Returns:
            QMP response
        """
        return self.execute('block-dirty-bitmap-clear', {
            'node': node,
            'name': name,
        })
    
    def enable_bitmap(self, node: str, name: str) -> Dict[str, Any]:
        """
        Enable a dirty bitmap (start recording).
        
        Args:
            node: Block device node name
            name: Bitmap name
            
        Returns:
            QMP response
        """
        return self.execute('block-dirty-bitmap-enable', {
            'node': node,
            'name': name,
        })
    
    def disable_bitmap(self, node: str, name: str) -> Dict[str, Any]:
        """
        Disable a dirty bitmap (stop recording).
        
        Args:
            node: Block device node name
            name: Bitmap name
            
        Returns:
            QMP response
        """
        return self.execute('block-dirty-bitmap-disable', {
            'node': node,
            'name': name,
        })
    
    def merge_bitmaps(
        self,
        node: str,
        target: str,
        bitmaps: List[Dict[str, str]]
    ) -> Dict[str, Any]:
        """
        Merge bitmaps into a target bitmap.
        
        Args:
            node: Block device node name
            target: Target bitmap name
            bitmaps: List of source bitmaps to merge
            
        Returns:
            QMP response
        """
        return self.execute('block-dirty-bitmap-merge', {
            'node': node,
            'target': target,
            'bitmaps': bitmaps,
        })
    
    def transaction(self, actions: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Execute a transaction with multiple actions.
        
        Args:
            actions: List of transaction actions
            
        Returns:
            QMP response
        """
        return self.execute('transaction', {'actions': actions})


class BitmapManager:
    """
    High-level bitmap management interface.
    
    This class provides methods for managing dirty bitmaps through
    both libvirt and direct QMP access.
    """
    
    def __init__(self, libvirt_manager=None):
        """
        Initialize BitmapManager.
        
        Args:
            libvirt_manager: Optional LibvirtManager instance
        """
        self.libvirt_manager = libvirt_manager
    
    def get_bitmaps_from_image(self, image_path: str) -> List[BitmapInfo]:
        """
        Get bitmap information from a qcow2 image file.
        
        Args:
            image_path: Path to qcow2 image
            
        Returns:
            List of BitmapInfo objects
        """
        bitmaps = []
        
        try:
            result = subprocess.run(
                ['qemu-img', 'info', '--output=json', image_path],
                capture_output=True,
                text=True,
                check=True
            )
            
            info = json.loads(result.stdout)
            format_specific = info.get('format-specific', {})
            data = format_specific.get('data', {})
            bitmap_list = data.get('bitmaps', [])
            
            for bm in bitmap_list:
                flags = bm.get('flags', [])
                bitmaps.append(BitmapInfo(
                    name=bm.get('name', ''),
                    granularity=bm.get('granularity', 65536),
                    count=0,  # Not available from qemu-img
                    recording='auto' in flags,
                    busy=False,
                    persistent=True,  # If in image, it's persistent
                    inconsistent='in-use' in flags,
                ))
        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to get bitmap info from {image_path}: {e}")
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse qemu-img output: {e}")
        
        return bitmaps
    
    def add_bitmap_to_image(
        self,
        image_path: str,
        name: str,
        granularity: int = 65536
    ):
        """
        Add a bitmap to an offline qcow2 image.
        
        Args:
            image_path: Path to qcow2 image
            name: Bitmap name
            granularity: Bitmap granularity
        """
        try:
            subprocess.run(
                [
                    'qemu-img', 'bitmap',
                    '--add', '-g', str(granularity),
                    '-f', 'qcow2',
                    image_path, name
                ],
                check=True,
                capture_output=True
            )
            logger.info(f"Added bitmap '{name}' to {image_path}")
        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to add bitmap: {e.stderr}")
            raise
    
    def remove_bitmap_from_image(self, image_path: str, name: str):
        """
        Remove a bitmap from an offline qcow2 image.
        
        Args:
            image_path: Path to qcow2 image
            name: Bitmap name
        """
        try:
            subprocess.run(
                [
                    'qemu-img', 'bitmap',
                    '--remove',
                    '-f', 'qcow2',
                    image_path, name
                ],
                check=True,
                capture_output=True
            )
            logger.info(f"Removed bitmap '{name}' from {image_path}")
        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to remove bitmap: {e.stderr}")
            raise
    
    def merge_bitmaps_in_image(
        self,
        image_path: str,
        source_bitmap: str,
        target_bitmap: str,
        source_file: Optional[str] = None
    ):
        """
        Merge a source bitmap into a target bitmap.
        
        Args:
            image_path: Path to qcow2 image
            source_bitmap: Source bitmap name
            target_bitmap: Target bitmap name
            source_file: Optional source file (if different from image_path)
        """
        try:
            cmd = [
                'qemu-img', 'bitmap',
                '--merge', source_bitmap,
                '-f', 'qcow2',
            ]
            
            if source_file:
                cmd.extend(['-b', source_file, '-F', 'qcow2'])
            
            cmd.extend([image_path, target_bitmap])
            
            subprocess.run(cmd, check=True, capture_output=True)
            logger.info(f"Merged bitmap '{source_bitmap}' into '{target_bitmap}'")
        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to merge bitmaps: {e.stderr}")
            raise
    
    def check_bitmap_health(
        self,
        image_path: str,
        bitmap_name: str,
        backing_chain: Optional[List[str]] = None
    ) -> Tuple[bool, str]:
        """
        Check if a bitmap is healthy and usable for incremental backup.
        
        Rules for valid bitmap:
        1. Active/topmost image must contain the bitmap
        2. If bitmap exists in backing images, must be contiguous (no gaps)
        3. All bitmaps must be recording
        4. All bitmaps must not be inconsistent
        
        Args:
            image_path: Path to topmost qcow2 image
            bitmap_name: Name of bitmap to check
            backing_chain: Optional list of backing image paths
            
        Returns:
            Tuple of (is_valid, message)
        """
        # Check topmost image
        bitmaps = self.get_bitmaps_from_image(image_path)
        bitmap = next((b for b in bitmaps if b.name == bitmap_name), None)
        
        if not bitmap:
            return False, f"Bitmap '{bitmap_name}' not found in topmost image"
        
        if bitmap.inconsistent:
            return False, f"Bitmap '{bitmap_name}' is inconsistent"
        
        if not bitmap.recording:
            return False, f"Bitmap '{bitmap_name}' is not recording"
        
        # Check backing chain if provided
        if backing_chain:
            found_gap = False
            
            for backing_path in backing_chain:
                backing_bitmaps = self.get_bitmaps_from_image(backing_path)
                backing_bitmap = next(
                    (b for b in backing_bitmaps if b.name == bitmap_name),
                    None
                )
                
                if backing_bitmap:
                    if found_gap:
                        return False, f"Gap in bitmap chain at {backing_path}"
                    
                    if backing_bitmap.inconsistent:
                        return False, f"Bitmap inconsistent in {backing_path}"
                    
                    if not backing_bitmap.recording:
                        return False, f"Bitmap not recording in {backing_path}"
                else:
                    found_gap = True
        
        return True, "Bitmap is healthy"
    
    def get_dirty_block_count(self, image_path: str, bitmap_name: str) -> int:
        """
        Get the count of dirty blocks for a bitmap.
        
        Args:
            image_path: Path to qcow2 image
            bitmap_name: Bitmap name
            
        Returns:
            Number of dirty bytes
        """
        bitmaps = self.get_bitmaps_from_image(image_path)
        bitmap = next((b for b in bitmaps if b.name == bitmap_name), None)
        
        if bitmap:
            return bitmap.count
        return 0
    
    def estimate_incremental_size(
        self,
        image_path: str,
        bitmap_name: str
    ) -> int:
        """
        Estimate the size of an incremental backup based on dirty bitmap.
        
        Args:
            image_path: Path to qcow2 image
            bitmap_name: Bitmap name
            
        Returns:
            Estimated backup size in bytes
        """
        # This is a rough estimate based on dirty block count
        # Actual size may vary due to compression and sparse handling
        return self.get_dirty_block_count(image_path, bitmap_name)
    
    def create_checkpoint_bitmaps(
        self,
        domain,
        checkpoint_name: str,
        disk_targets: List[str],
        granularity: int = 65536
    ) -> str:
        """
        Create checkpoint XML with bitmaps for specified disks.
        
        Args:
            domain: Libvirt domain object
            checkpoint_name: Name for the checkpoint
            disk_targets: List of disk target names
            granularity: Bitmap granularity
            
        Returns:
            Checkpoint XML string
        """
        disk_elements = []
        for target in disk_targets:
            disk_elements.append(
                f'    <disk name="{target}" checkpoint="bitmap" bitmap="{checkpoint_name}"/>'
            )
        
        checkpoint_xml = f"""<domaincheckpoint>
  <name>{checkpoint_name}</name>
  <description>SIMNET Backup checkpoint</description>
  <disks>
{chr(10).join(disk_elements)}
  </disks>
</domaincheckpoint>"""
        
        return checkpoint_xml
    
    def cleanup_old_bitmaps(
        self,
        image_path: str,
        keep_bitmaps: List[str],
        prefix: str = "simnet-backup"
    ):
        """
        Clean up old backup bitmaps, keeping only specified ones.
        
        Args:
            image_path: Path to qcow2 image
            keep_bitmaps: List of bitmap names to keep
            prefix: Prefix for backup bitmaps
        """
        bitmaps = self.get_bitmaps_from_image(image_path)
        
        for bitmap in bitmaps:
            if bitmap.name.startswith(prefix) and bitmap.name not in keep_bitmaps:
                try:
                    self.remove_bitmap_from_image(image_path, bitmap.name)
                except Exception as e:
                    logger.warning(f"Failed to remove old bitmap {bitmap.name}: {e}")
