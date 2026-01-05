"""
SIMNET Backup Agent Configuration Module

This module handles configuration management for the backup agent.
"""

import os
import json
import logging
from dataclasses import dataclass, field
from typing import Optional, Dict, Any
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class BackupConfig:
    """Configuration for the backup agent."""
    
    # Libvirt connection settings
    libvirt_uri: str = "qemu:///system"
    
    # Backup storage settings
    backup_base_path: str = "/var/lib/simnet-backup"
    temp_scratch_path: str = "/var/tmp/simnet-backup"
    
    # NBD settings
    nbd_socket_path: str = "/var/tmp/simnet-backup/nbd"
    nbd_timeout: int = 300  # seconds
    
    # Bitmap settings
    bitmap_granularity: int = 65536  # 64KB default
    bitmap_name_prefix: str = "simnet-backup"
    
    # Transfer settings
    block_size: int = 4194304  # 4MB for data transfer
    max_concurrent_backups: int = 2
    
    # Compression settings
    compression_enabled: bool = True
    compression_level: int = 6  # zlib compression level (1-9)
    
    # Retention settings
    default_retention_days: int = 30
    max_incremental_chain_length: int = 14
    
    # CloudStack integration
    cloudstack_api_url: Optional[str] = None
    cloudstack_api_key: Optional[str] = None
    cloudstack_secret_key: Optional[str] = None
    
    # Agent settings
    agent_id: Optional[str] = None
    agent_port: int = 8443
    agent_ssl_cert: Optional[str] = None
    agent_ssl_key: Optional[str] = None
    
    # Logging
    log_level: str = "INFO"
    log_file: str = "/var/log/simnet-backup/agent.log"
    
    def __post_init__(self):
        """Validate and create necessary directories."""
        for path in [self.backup_base_path, self.temp_scratch_path, 
                     self.nbd_socket_path, os.path.dirname(self.log_file)]:
            Path(path).mkdir(parents=True, exist_ok=True)
    
    @classmethod
    def from_file(cls, config_path: str) -> 'BackupConfig':
        """Load configuration from a JSON file."""
        with open(config_path, 'r') as f:
            config_data = json.load(f)
        return cls(**config_data)
    
    @classmethod
    def from_env(cls) -> 'BackupConfig':
        """Load configuration from environment variables."""
        config_data = {}
        
        env_mappings = {
            'SIMNET_LIBVIRT_URI': 'libvirt_uri',
            'SIMNET_BACKUP_PATH': 'backup_base_path',
            'SIMNET_TEMP_PATH': 'temp_scratch_path',
            'SIMNET_NBD_SOCKET_PATH': 'nbd_socket_path',
            'SIMNET_NBD_TIMEOUT': ('nbd_timeout', int),
            'SIMNET_BITMAP_GRANULARITY': ('bitmap_granularity', int),
            'SIMNET_BLOCK_SIZE': ('block_size', int),
            'SIMNET_MAX_CONCURRENT': ('max_concurrent_backups', int),
            'SIMNET_COMPRESSION_ENABLED': ('compression_enabled', lambda x: x.lower() == 'true'),
            'SIMNET_COMPRESSION_LEVEL': ('compression_level', int),
            'SIMNET_RETENTION_DAYS': ('default_retention_days', int),
            'SIMNET_MAX_CHAIN_LENGTH': ('max_incremental_chain_length', int),
            'SIMNET_CS_API_URL': 'cloudstack_api_url',
            'SIMNET_CS_API_KEY': 'cloudstack_api_key',
            'SIMNET_CS_SECRET_KEY': 'cloudstack_secret_key',
            'SIMNET_AGENT_ID': 'agent_id',
            'SIMNET_AGENT_PORT': ('agent_port', int),
            'SIMNET_SSL_CERT': 'agent_ssl_cert',
            'SIMNET_SSL_KEY': 'agent_ssl_key',
            'SIMNET_LOG_LEVEL': 'log_level',
            'SIMNET_LOG_FILE': 'log_file',
        }
        
        for env_var, mapping in env_mappings.items():
            value = os.environ.get(env_var)
            if value is not None:
                if isinstance(mapping, tuple):
                    field_name, converter = mapping
                    config_data[field_name] = converter(value)
                else:
                    config_data[mapping] = value
        
        return cls(**config_data)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert configuration to dictionary."""
        return {
            'libvirt_uri': self.libvirt_uri,
            'backup_base_path': self.backup_base_path,
            'temp_scratch_path': self.temp_scratch_path,
            'nbd_socket_path': self.nbd_socket_path,
            'nbd_timeout': self.nbd_timeout,
            'bitmap_granularity': self.bitmap_granularity,
            'bitmap_name_prefix': self.bitmap_name_prefix,
            'block_size': self.block_size,
            'max_concurrent_backups': self.max_concurrent_backups,
            'compression_enabled': self.compression_enabled,
            'compression_level': self.compression_level,
            'default_retention_days': self.default_retention_days,
            'max_incremental_chain_length': self.max_incremental_chain_length,
            'cloudstack_api_url': self.cloudstack_api_url,
            'agent_id': self.agent_id,
            'agent_port': self.agent_port,
            'log_level': self.log_level,
            'log_file': self.log_file,
        }
    
    def save(self, config_path: str):
        """Save configuration to a JSON file."""
        with open(config_path, 'w') as f:
            json.dump(self.to_dict(), f, indent=2)


def setup_logging(config: BackupConfig):
    """Setup logging based on configuration."""
    log_format = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    
    logging.basicConfig(
        level=getattr(logging, config.log_level.upper()),
        format=log_format,
        handlers=[
            logging.FileHandler(config.log_file),
            logging.StreamHandler()
        ]
    )
    
    logger.info(f"Logging initialized at level {config.log_level}")
