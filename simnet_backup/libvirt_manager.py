"""
SIMNET Backup Agent - Libvirt Connection Manager

This module handles connections to libvirt and provides domain management utilities.
"""

import logging
from typing import Optional, List, Dict, Any
from contextlib import contextmanager
from xml.etree import ElementTree as ET

logger = logging.getLogger(__name__)

# Try to import libvirt, provide mock for development
try:
    import libvirt
    LIBVIRT_AVAILABLE = True
except ImportError:
    LIBVIRT_AVAILABLE = False
    logger.warning("libvirt module not available - running in mock mode")


class LibvirtConnectionError(Exception):
    """Exception raised for libvirt connection errors."""
    pass


class DomainNotFoundError(Exception):
    """Exception raised when a domain is not found."""
    pass


class LibvirtManager:
    """
    Manages libvirt connections and provides domain operations.
    
    This class provides a high-level interface for interacting with libvirt,
    including domain lookup, disk information retrieval, and checkpoint management.
    """
    
    def __init__(self, uri: str = "qemu:///system"):
        """
        Initialize the LibvirtManager.
        
        Args:
            uri: The libvirt connection URI (default: qemu:///system)
        """
        self.uri = uri
        self._conn: Optional[Any] = None
    
    @property
    def conn(self):
        """Get or establish a libvirt connection."""
        if self._conn is None:
            self._connect()
        return self._conn
    
    def _connect(self):
        """Establish connection to libvirt."""
        if not LIBVIRT_AVAILABLE:
            raise LibvirtConnectionError("libvirt module not available")
        
        try:
            self._conn = libvirt.open(self.uri)
            if self._conn is None:
                raise LibvirtConnectionError(f"Failed to connect to {self.uri}")
            logger.info(f"Connected to libvirt at {self.uri}")
        except libvirt.libvirtError as e:
            raise LibvirtConnectionError(f"Libvirt connection error: {e}")
    
    def close(self):
        """Close the libvirt connection."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None
            logger.info("Libvirt connection closed")
    
    @contextmanager
    def connection(self):
        """Context manager for libvirt connection."""
        try:
            yield self.conn
        finally:
            pass  # Keep connection open for reuse
    
    def get_domain(self, domain_name: str):
        """
        Get a domain by name.
        
        Args:
            domain_name: The name of the domain
            
        Returns:
            The libvirt domain object
            
        Raises:
            DomainNotFoundError: If the domain is not found
        """
        try:
            domain = self.conn.lookupByName(domain_name)
            return domain
        except libvirt.libvirtError as e:
            raise DomainNotFoundError(f"Domain '{domain_name}' not found: {e}")
    
    def get_domain_by_uuid(self, uuid: str):
        """
        Get a domain by UUID.
        
        Args:
            uuid: The UUID of the domain
            
        Returns:
            The libvirt domain object
        """
        try:
            domain = self.conn.lookupByUUIDString(uuid)
            return domain
        except libvirt.libvirtError as e:
            raise DomainNotFoundError(f"Domain with UUID '{uuid}' not found: {e}")
    
    def list_domains(self, active_only: bool = False) -> List[Dict[str, Any]]:
        """
        List all domains.
        
        Args:
            active_only: If True, only list running domains
            
        Returns:
            List of domain information dictionaries
        """
        domains = []
        
        flags = 0
        if active_only:
            flags = libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE
        else:
            flags = (libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE | 
                     libvirt.VIR_CONNECT_LIST_DOMAINS_INACTIVE)
        
        for domain in self.conn.listAllDomains(flags):
            info = domain.info()
            domains.append({
                'name': domain.name(),
                'uuid': domain.UUIDString(),
                'state': info[0],
                'max_memory': info[1],
                'memory': info[2],
                'vcpus': info[3],
                'cpu_time': info[4],
            })
        
        return domains
    
    def get_domain_disks(self, domain) -> List[Dict[str, Any]]:
        """
        Get disk information for a domain.
        
        Args:
            domain: The libvirt domain object
            
        Returns:
            List of disk information dictionaries
        """
        disks = []
        xml_desc = domain.XMLDesc()
        root = ET.fromstring(xml_desc)
        
        for disk in root.findall(".//disk"):
            disk_type = disk.get('type')
            device = disk.get('device')
            
            # Skip non-disk devices (cdrom, floppy)
            if device != 'disk':
                continue
            
            target = disk.find('target')
            source = disk.find('source')
            driver = disk.find('driver')
            
            disk_info = {
                'type': disk_type,
                'device': device,
                'target': target.get('dev') if target is not None else None,
                'bus': target.get('bus') if target is not None else None,
            }
            
            # Get source path based on disk type
            if source is not None:
                if disk_type == 'file':
                    disk_info['source'] = source.get('file')
                elif disk_type == 'block':
                    disk_info['source'] = source.get('dev')
                elif disk_type == 'network':
                    disk_info['source'] = source.get('name')
                    disk_info['protocol'] = source.get('protocol')
            
            # Get driver information
            if driver is not None:
                disk_info['driver_name'] = driver.get('name')
                disk_info['driver_type'] = driver.get('type')
            
            disks.append(disk_info)
        
        return disks
    
    def is_domain_running(self, domain) -> bool:
        """Check if a domain is running."""
        return domain.isActive() == 1
    
    def get_domain_checkpoints(self, domain) -> List[str]:
        """
        Get list of checkpoints for a domain.
        
        Args:
            domain: The libvirt domain object
            
        Returns:
            List of checkpoint names
        """
        try:
            checkpoints = domain.listAllCheckpoints()
            return [cp.getName() for cp in checkpoints]
        except libvirt.libvirtError as e:
            logger.warning(f"Failed to list checkpoints: {e}")
            return []
    
    def get_checkpoint_xml(self, domain, checkpoint_name: str) -> str:
        """
        Get the XML description of a checkpoint.
        
        Args:
            domain: The libvirt domain object
            checkpoint_name: The name of the checkpoint
            
        Returns:
            The checkpoint XML as a string
        """
        checkpoint = domain.checkpointLookupByName(checkpoint_name)
        return checkpoint.getXMLDesc()
    
    def delete_checkpoint(self, domain, checkpoint_name: str):
        """
        Delete a checkpoint.
        
        Args:
            domain: The libvirt domain object
            checkpoint_name: The name of the checkpoint to delete
        """
        try:
            checkpoint = domain.checkpointLookupByName(checkpoint_name)
            checkpoint.delete()
            logger.info(f"Deleted checkpoint: {checkpoint_name}")
        except libvirt.libvirtError as e:
            logger.error(f"Failed to delete checkpoint {checkpoint_name}: {e}")
            raise
    
    def get_block_info(self, domain, disk_path: str) -> Dict[str, int]:
        """
        Get block device information.
        
        Args:
            domain: The libvirt domain object
            disk_path: The path to the disk device
            
        Returns:
            Dictionary with capacity, allocation, and physical size
        """
        try:
            info = domain.blockInfo(disk_path)
            return {
                'capacity': info[0],
                'allocation': info[1],
                'physical': info[2],
            }
        except libvirt.libvirtError as e:
            logger.error(f"Failed to get block info for {disk_path}: {e}")
            raise
    
    def get_dirty_bitmaps(self, domain, disk_target: str) -> List[Dict[str, Any]]:
        """
        Get dirty bitmap information for a disk.
        
        This queries the domain's block device for bitmap information.
        
        Args:
            domain: The libvirt domain object
            disk_target: The target device name (e.g., 'vda')
            
        Returns:
            List of bitmap information dictionaries
        """
        # This would typically use QMP to query bitmap info
        # For now, we return checkpoint-based bitmap info
        bitmaps = []
        
        for checkpoint_name in self.get_domain_checkpoints(domain):
            try:
                cp_xml = self.get_checkpoint_xml(domain, checkpoint_name)
                root = ET.fromstring(cp_xml)
                
                for disk in root.findall(".//disk"):
                    if disk.get('name') == disk_target:
                        bitmap = disk.get('bitmap')
                        if bitmap:
                            bitmaps.append({
                                'name': bitmap,
                                'checkpoint': checkpoint_name,
                                'recording': True,  # Assume active if exists
                            })
            except Exception as e:
                logger.warning(f"Error parsing checkpoint {checkpoint_name}: {e}")
        
        return bitmaps
