"""
SIMNET Backup Agent - CloudStack Integration Module

This module provides integration with Apache CloudStack for backup management.
It handles communication with CloudStack API and maps CloudStack VMs to libvirt domains.
"""

import os
import hmac
import base64
import hashlib
import logging
import urllib.parse
from datetime import datetime
from typing import Optional, List, Dict, Any
from dataclasses import dataclass

import requests

logger = logging.getLogger(__name__)


@dataclass
class CloudStackVM:
    """CloudStack virtual machine information."""
    id: str
    name: str
    display_name: str
    instance_name: str  # This is the libvirt domain name
    state: str
    host_id: Optional[str]
    host_name: Optional[str]
    zone_id: str
    zone_name: str
    template_id: str
    service_offering_id: str
    cpus: int
    memory_mb: int
    root_volume_id: Optional[str]
    
    @classmethod
    def from_api_response(cls, data: Dict[str, Any]) -> 'CloudStackVM':
        """Create from CloudStack API response."""
        return cls(
            id=data.get('id', ''),
            name=data.get('name', ''),
            display_name=data.get('displayname', ''),
            instance_name=data.get('instancename', ''),
            state=data.get('state', ''),
            host_id=data.get('hostid'),
            host_name=data.get('hostname'),
            zone_id=data.get('zoneid', ''),
            zone_name=data.get('zonename', ''),
            template_id=data.get('templateid', ''),
            service_offering_id=data.get('serviceofferingid', ''),
            cpus=data.get('cpunumber', 0),
            memory_mb=data.get('memory', 0),
            root_volume_id=data.get('rootdeviceid'),
        )


@dataclass
class CloudStackVolume:
    """CloudStack volume information."""
    id: str
    name: str
    type: str  # ROOT or DATADISK
    size_bytes: int
    path: str
    storage_pool_id: str
    vm_id: Optional[str]
    device_id: int
    
    @classmethod
    def from_api_response(cls, data: Dict[str, Any]) -> 'CloudStackVolume':
        """Create from CloudStack API response."""
        return cls(
            id=data.get('id', ''),
            name=data.get('name', ''),
            type=data.get('type', ''),
            size_bytes=data.get('size', 0),
            path=data.get('path', ''),
            storage_pool_id=data.get('storageid', ''),
            vm_id=data.get('virtualmachineid'),
            device_id=data.get('deviceid', 0),
        )


class CloudStackClient:
    """
    Client for CloudStack API.
    
    This class handles authentication and communication with CloudStack API.
    """
    
    def __init__(
        self,
        api_url: str,
        api_key: str,
        secret_key: str,
        verify_ssl: bool = True
    ):
        """
        Initialize CloudStack client.
        
        Args:
            api_url: CloudStack API URL
            api_key: API key
            secret_key: Secret key
            verify_ssl: Whether to verify SSL certificates
        """
        self.api_url = api_url.rstrip('/')
        self.api_key = api_key
        self.secret_key = secret_key
        self.verify_ssl = verify_ssl
        self.session = requests.Session()
    
    def _sign_request(self, params: Dict[str, str]) -> str:
        """
        Sign a CloudStack API request.
        
        Args:
            params: Request parameters
            
        Returns:
            Signature string
        """
        # Sort parameters and create query string
        sorted_params = sorted(params.items())
        query_string = '&'.join(
            f"{k.lower()}={urllib.parse.quote_plus(str(v)).lower()}"
            for k, v in sorted_params
        )
        
        # Create HMAC signature
        signature = hmac.new(
            self.secret_key.encode('utf-8'),
            query_string.encode('utf-8'),
            hashlib.sha1
        ).digest()
        
        return base64.b64encode(signature).decode('utf-8')
    
    def _make_request(
        self,
        command: str,
        params: Optional[Dict[str, Any]] = None,
        method: str = 'GET'
    ) -> Dict[str, Any]:
        """
        Make a CloudStack API request.
        
        Args:
            command: API command name
            params: Additional parameters
            method: HTTP method
            
        Returns:
            API response
        """
        request_params = {
            'command': command,
            'apiKey': self.api_key,
            'response': 'json',
        }
        
        if params:
            request_params.update(params)
        
        # Sign the request
        signature = self._sign_request(request_params)
        request_params['signature'] = signature
        
        # Make the request
        url = f"{self.api_url}/client/api"
        
        try:
            if method == 'GET':
                response = self.session.get(
                    url,
                    params=request_params,
                    verify=self.verify_ssl
                )
            else:
                response = self.session.post(
                    url,
                    data=request_params,
                    verify=self.verify_ssl
                )
            
            response.raise_for_status()
            return response.json()
            
        except requests.RequestException as e:
            logger.error(f"CloudStack API request failed: {e}")
            raise
    
    def list_virtual_machines(
        self,
        zone_id: Optional[str] = None,
        host_id: Optional[str] = None,
        state: Optional[str] = None
    ) -> List[CloudStackVM]:
        """
        List virtual machines.
        
        Args:
            zone_id: Filter by zone
            host_id: Filter by host
            state: Filter by state
            
        Returns:
            List of CloudStackVM objects
        """
        params = {'listall': 'true'}
        
        if zone_id:
            params['zoneid'] = zone_id
        if host_id:
            params['hostid'] = host_id
        if state:
            params['state'] = state
        
        response = self._make_request('listVirtualMachines', params)
        
        vms = []
        vm_response = response.get('listvirtualmachinesresponse', {})
        
        for vm_data in vm_response.get('virtualmachine', []):
            vms.append(CloudStackVM.from_api_response(vm_data))
        
        return vms
    
    def get_virtual_machine(self, vm_id: str) -> Optional[CloudStackVM]:
        """
        Get a specific virtual machine.
        
        Args:
            vm_id: VM ID
            
        Returns:
            CloudStackVM or None if not found
        """
        response = self._make_request('listVirtualMachines', {'id': vm_id})
        
        vm_response = response.get('listvirtualmachinesresponse', {})
        vms = vm_response.get('virtualmachine', [])
        
        if vms:
            return CloudStackVM.from_api_response(vms[0])
        return None
    
    def list_volumes(
        self,
        vm_id: Optional[str] = None,
        zone_id: Optional[str] = None,
        volume_type: Optional[str] = None
    ) -> List[CloudStackVolume]:
        """
        List volumes.
        
        Args:
            vm_id: Filter by VM
            zone_id: Filter by zone
            volume_type: Filter by type (ROOT, DATADISK)
            
        Returns:
            List of CloudStackVolume objects
        """
        params = {'listall': 'true'}
        
        if vm_id:
            params['virtualmachineid'] = vm_id
        if zone_id:
            params['zoneid'] = zone_id
        if volume_type:
            params['type'] = volume_type
        
        response = self._make_request('listVolumes', params)
        
        volumes = []
        vol_response = response.get('listvolumesresponse', {})
        
        for vol_data in vol_response.get('volume', []):
            volumes.append(CloudStackVolume.from_api_response(vol_data))
        
        return volumes
    
    def list_hosts(
        self,
        zone_id: Optional[str] = None,
        host_type: str = 'Routing'
    ) -> List[Dict[str, Any]]:
        """
        List hosts.
        
        Args:
            zone_id: Filter by zone
            host_type: Host type (Routing for KVM hosts)
            
        Returns:
            List of host information
        """
        params = {'type': host_type}
        
        if zone_id:
            params['zoneid'] = zone_id
        
        response = self._make_request('listHosts', params)
        
        host_response = response.get('listhostsresponse', {})
        return host_response.get('host', [])
    
    def get_host_for_vm(self, vm_id: str) -> Optional[Dict[str, Any]]:
        """
        Get the host running a specific VM.
        
        Args:
            vm_id: VM ID
            
        Returns:
            Host information or None
        """
        vm = self.get_virtual_machine(vm_id)
        if not vm or not vm.host_id:
            return None
        
        hosts = self.list_hosts()
        for host in hosts:
            if host.get('id') == vm.host_id:
                return host
        
        return None


class CloudStackIntegration:
    """
    Integration layer between CloudStack and backup agent.
    
    This class maps CloudStack VMs to libvirt domains and coordinates
    backup operations with CloudStack metadata.
    """
    
    def __init__(
        self,
        cloudstack_client: CloudStackClient,
        backup_manager,
        restore_manager
    ):
        """
        Initialize CloudStack integration.
        
        Args:
            cloudstack_client: CloudStackClient instance
            backup_manager: BackupManager instance
            restore_manager: RestoreManager instance
        """
        self.cs_client = cloudstack_client
        self.backup_manager = backup_manager
        self.restore_manager = restore_manager
    
    def get_libvirt_domain_name(self, vm_id: str) -> Optional[str]:
        """
        Get the libvirt domain name for a CloudStack VM.
        
        Args:
            vm_id: CloudStack VM ID
            
        Returns:
            Libvirt domain name (instance name)
        """
        vm = self.cs_client.get_virtual_machine(vm_id)
        if vm:
            return vm.instance_name
        return None
    
    def get_vm_disks(self, vm_id: str) -> List[Dict[str, Any]]:
        """
        Get disk information for a CloudStack VM.
        
        Args:
            vm_id: CloudStack VM ID
            
        Returns:
            List of disk information
        """
        volumes = self.cs_client.list_volumes(vm_id=vm_id)
        
        disks = []
        for vol in volumes:
            # Map CloudStack device ID to libvirt target
            # CloudStack: 0 = ROOT (vda), 1+ = DATA (vdb, vdc, ...)
            target = f"vd{chr(ord('a') + vol.device_id)}"
            
            disks.append({
                'volume_id': vol.id,
                'name': vol.name,
                'type': vol.type,
                'target': target,
                'size_bytes': vol.size_bytes,
                'path': vol.path,
            })
        
        return disks
    
    def backup_vm(
        self,
        vm_id: str,
        backup_type: str = 'full',
        parent_backup_id: Optional[str] = None,
        progress_callback=None
    ) -> Dict[str, Any]:
        """
        Create a backup for a CloudStack VM.
        
        Args:
            vm_id: CloudStack VM ID
            backup_type: Backup type (full, incremental)
            parent_backup_id: Parent backup ID for incremental
            progress_callback: Progress callback
            
        Returns:
            Backup result with CloudStack metadata
        """
        from .backup import BackupType
        
        # Get VM information
        vm = self.cs_client.get_virtual_machine(vm_id)
        if not vm:
            raise ValueError(f"VM {vm_id} not found in CloudStack")
        
        # Get libvirt domain name
        domain_name = vm.instance_name
        
        # Map backup type
        backup_type_enum = BackupType.FULL
        if backup_type.lower() == 'incremental':
            backup_type_enum = BackupType.INCREMENTAL
        elif backup_type.lower() == 'differential':
            backup_type_enum = BackupType.DIFFERENTIAL
        
        # Create backup
        metadata = self.backup_manager.create_backup(
            domain_name=domain_name,
            backup_type=backup_type_enum,
            parent_backup_id=parent_backup_id,
            progress_callback=progress_callback
        )
        
        # Add CloudStack metadata
        result = metadata.to_dict()
        result['cloudstack'] = {
            'vm_id': vm_id,
            'vm_name': vm.name,
            'display_name': vm.display_name,
            'zone_id': vm.zone_id,
            'zone_name': vm.zone_name,
            'host_id': vm.host_id,
            'host_name': vm.host_name,
        }
        
        return result
    
    def restore_vm(
        self,
        backup_id: str,
        restore_mode: str = 'in_place',
        new_vm_name: Optional[str] = None,
        progress_callback=None
    ) -> Dict[str, Any]:
        """
        Restore a CloudStack VM from backup.
        
        Args:
            backup_id: Backup ID to restore
            restore_mode: Restore mode (in_place, new_vm)
            new_vm_name: Name for new VM
            progress_callback: Progress callback
            
        Returns:
            Restore result
        """
        from .restore import RestoreMode
        
        # Map restore mode
        mode = RestoreMode.IN_PLACE
        if restore_mode.lower() == 'new_vm':
            mode = RestoreMode.NEW_VM
        elif restore_mode.lower() == 'alternate':
            mode = RestoreMode.ALTERNATE
        
        # Perform restore
        result = self.restore_manager.restore_backup(
            backup_id=backup_id,
            mode=mode,
            target_domain_name=new_vm_name,
            progress_callback=progress_callback
        )
        
        return result.to_dict()
    
    def list_vm_backups(self, vm_id: str) -> List[Dict[str, Any]]:
        """
        List backups for a CloudStack VM.
        
        Args:
            vm_id: CloudStack VM ID
            
        Returns:
            List of backup metadata
        """
        # Get libvirt domain name
        domain_name = self.get_libvirt_domain_name(vm_id)
        if not domain_name:
            return []
        
        # Get backups
        backups = self.backup_manager.list_backups(domain_name)
        
        return [b.to_dict() for b in backups]
    
    def delete_vm_backup(self, backup_id: str):
        """
        Delete a VM backup.
        
        Args:
            backup_id: Backup ID to delete
        """
        self.backup_manager.delete_backup(backup_id)
    
    def get_backup_schedule(self, vm_id: str) -> Optional[Dict[str, Any]]:
        """
        Get backup schedule for a VM.
        
        This would integrate with CloudStack's snapshot scheduling
        or a custom scheduling system.
        
        Args:
            vm_id: CloudStack VM ID
            
        Returns:
            Schedule information or None
        """
        # This would be implemented based on your scheduling system
        # Could use CloudStack's recurring snapshot policies or custom
        return None
    
    def set_backup_schedule(
        self,
        vm_id: str,
        schedule_type: str,
        interval: int,
        retention: int,
        start_time: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Set backup schedule for a VM.
        
        Args:
            vm_id: CloudStack VM ID
            schedule_type: Schedule type (hourly, daily, weekly, monthly)
            interval: Interval value
            retention: Number of backups to retain
            start_time: Start time for schedule
            
        Returns:
            Schedule information
        """
        # This would be implemented based on your scheduling system
        raise NotImplementedError("Backup scheduling not yet implemented")


class BackupAgentAPI:
    """
    REST API for the backup agent.
    
    This class provides HTTP endpoints for backup operations,
    designed to be called from the CloudStack control plane.
    """
    
    def __init__(
        self,
        cloudstack_integration: CloudStackIntegration,
        host: str = '0.0.0.0',
        port: int = 8443
    ):
        """
        Initialize the API.
        
        Args:
            cloudstack_integration: CloudStackIntegration instance
            host: Host to bind to
            port: Port to listen on
        """
        self.integration = cloudstack_integration
        self.host = host
        self.port = port
        self._app = None
    
    def create_app(self):
        """Create the Flask application."""
        from flask import Flask, request, jsonify
        
        app = Flask(__name__)
        
        @app.route('/health', methods=['GET'])
        def health():
            return jsonify({'status': 'healthy'})
        
        @app.route('/api/v1/backup', methods=['POST'])
        def create_backup():
            data = request.json
            
            vm_id = data.get('vm_id')
            backup_type = data.get('backup_type', 'full')
            parent_backup_id = data.get('parent_backup_id')
            
            if not vm_id:
                return jsonify({'error': 'vm_id is required'}), 400
            
            try:
                result = self.integration.backup_vm(
                    vm_id=vm_id,
                    backup_type=backup_type,
                    parent_backup_id=parent_backup_id
                )
                return jsonify(result)
            except Exception as e:
                logger.error(f"Backup failed: {e}")
                return jsonify({'error': str(e)}), 500
        
        @app.route('/api/v1/backup/<backup_id>', methods=['GET'])
        def get_backup(backup_id):
            backup = self.integration.backup_manager.get_backup(backup_id)
            if backup:
                return jsonify(backup.to_dict())
            return jsonify({'error': 'Backup not found'}), 404
        
        @app.route('/api/v1/backup/<backup_id>', methods=['DELETE'])
        def delete_backup(backup_id):
            try:
                self.integration.delete_vm_backup(backup_id)
                return jsonify({'status': 'deleted'})
            except Exception as e:
                return jsonify({'error': str(e)}), 500
        
        @app.route('/api/v1/vm/<vm_id>/backups', methods=['GET'])
        def list_backups(vm_id):
            backups = self.integration.list_vm_backups(vm_id)
            return jsonify({'backups': backups})
        
        @app.route('/api/v1/restore', methods=['POST'])
        def restore_backup():
            data = request.json
            
            backup_id = data.get('backup_id')
            restore_mode = data.get('restore_mode', 'in_place')
            new_vm_name = data.get('new_vm_name')
            
            if not backup_id:
                return jsonify({'error': 'backup_id is required'}), 400
            
            try:
                result = self.integration.restore_vm(
                    backup_id=backup_id,
                    restore_mode=restore_mode,
                    new_vm_name=new_vm_name
                )
                return jsonify(result)
            except Exception as e:
                logger.error(f"Restore failed: {e}")
                return jsonify({'error': str(e)}), 500
        
        self._app = app
        return app
    
    def run(self, ssl_cert: Optional[str] = None, ssl_key: Optional[str] = None):
        """
        Run the API server.
        
        Args:
            ssl_cert: Path to SSL certificate
            ssl_key: Path to SSL key
        """
        if self._app is None:
            self.create_app()
        
        ssl_context = None
        if ssl_cert and ssl_key:
            ssl_context = (ssl_cert, ssl_key)
        
        self._app.run(
            host=self.host,
            port=self.port,
            ssl_context=ssl_context
        )
