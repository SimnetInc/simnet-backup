"""
SIMNET Backup Agent - Main Entry Point

This module provides the main entry point for the backup agent daemon.
"""

import os
import sys
import signal
import logging
import argparse
from typing import Optional

from .config import BackupConfig, setup_logging
from .libvirt_manager import LibvirtManager
from .backup import BackupManager
from .restore import RestoreManager
from .cloudstack import CloudStackClient, CloudStackIntegration, BackupAgentAPI

logger = logging.getLogger(__name__)


class BackupAgent:
    """
    Main backup agent class.
    
    This class initializes and manages all backup agent components.
    """
    
    def __init__(self, config: BackupConfig):
        """
        Initialize the backup agent.
        
        Args:
            config: Backup configuration
        """
        self.config = config
        self.libvirt_mgr: Optional[LibvirtManager] = None
        self.backup_manager: Optional[BackupManager] = None
        self.restore_manager: Optional[RestoreManager] = None
        self.cloudstack_client: Optional[CloudStackClient] = None
        self.cloudstack_integration: Optional[CloudStackIntegration] = None
        self.api: Optional[BackupAgentAPI] = None
        self._running = False
    
    def initialize(self):
        """Initialize all components."""
        logger.info("Initializing backup agent...")
        
        # Setup logging
        setup_logging(self.config)
        
        # Initialize libvirt manager
        self.libvirt_mgr = LibvirtManager(self.config.libvirt_uri)
        
        # Initialize backup manager
        self.backup_manager = BackupManager(self.config)
        
        # Initialize restore manager
        self.restore_manager = RestoreManager(self.config)
        
        # Initialize CloudStack client if configured
        if self.config.cloudstack_api_url:
            self.cloudstack_client = CloudStackClient(
                api_url=self.config.cloudstack_api_url,
                api_key=self.config.cloudstack_api_key,
                secret_key=self.config.cloudstack_secret_key
            )
            
            self.cloudstack_integration = CloudStackIntegration(
                cloudstack_client=self.cloudstack_client,
                backup_manager=self.backup_manager,
                restore_manager=self.restore_manager
            )
            
            # Initialize API
            self.api = BackupAgentAPI(
                cloudstack_integration=self.cloudstack_integration,
                host='0.0.0.0',
                port=self.config.agent_port
            )
        
        logger.info("Backup agent initialized successfully")
    
    def start(self):
        """Start the backup agent."""
        if self._running:
            logger.warning("Agent is already running")
            return
        
        self._running = True
        logger.info("Starting backup agent...")
        
        # Setup signal handlers
        signal.signal(signal.SIGTERM, self._handle_signal)
        signal.signal(signal.SIGINT, self._handle_signal)
        
        # Start API server if configured
        if self.api:
            logger.info(f"Starting API server on port {self.config.agent_port}")
            self.api.run(
                ssl_cert=self.config.agent_ssl_cert,
                ssl_key=self.config.agent_ssl_key
            )
        else:
            logger.info("No CloudStack configuration, running in standalone mode")
            # In standalone mode, just wait for signals
            signal.pause()
    
    def stop(self):
        """Stop the backup agent."""
        if not self._running:
            return
        
        logger.info("Stopping backup agent...")
        self._running = False
        
        # Close libvirt connection
        if self.libvirt_mgr:
            self.libvirt_mgr.close()
        
        logger.info("Backup agent stopped")
    
    def _handle_signal(self, signum, frame):
        """Handle shutdown signals."""
        logger.info(f"Received signal {signum}, shutting down...")
        self.stop()
        sys.exit(0)


def create_agent_from_args() -> BackupAgent:
    """
    Create backup agent from command line arguments.
    
    Returns:
        Configured BackupAgent instance
    """
    parser = argparse.ArgumentParser(
        description='SIMNET Backup Agent for KVM/CloudStack'
    )
    
    parser.add_argument(
        '-c', '--config',
        help='Path to configuration file',
        default='/etc/simnet-backup/config.json'
    )
    
    parser.add_argument(
        '--libvirt-uri',
        help='Libvirt connection URI',
        default='qemu:///system'
    )
    
    parser.add_argument(
        '--backup-path',
        help='Base path for backups',
        default='/var/lib/simnet-backup'
    )
    
    parser.add_argument(
        '--port',
        help='API port',
        type=int,
        default=8443
    )
    
    parser.add_argument(
        '--cloudstack-url',
        help='CloudStack API URL'
    )
    
    parser.add_argument(
        '--cloudstack-api-key',
        help='CloudStack API key'
    )
    
    parser.add_argument(
        '--cloudstack-secret-key',
        help='CloudStack secret key'
    )
    
    parser.add_argument(
        '--ssl-cert',
        help='Path to SSL certificate'
    )
    
    parser.add_argument(
        '--ssl-key',
        help='Path to SSL key'
    )
    
    parser.add_argument(
        '--log-level',
        help='Logging level',
        default='INFO',
        choices=['DEBUG', 'INFO', 'WARNING', 'ERROR']
    )
    
    args = parser.parse_args()
    
    # Load config from file if exists
    if os.path.exists(args.config):
        config = BackupConfig.from_file(args.config)
    else:
        config = BackupConfig()
    
    # Override with command line arguments
    if args.libvirt_uri:
        config.libvirt_uri = args.libvirt_uri
    if args.backup_path:
        config.backup_base_path = args.backup_path
    if args.port:
        config.agent_port = args.port
    if args.cloudstack_url:
        config.cloudstack_api_url = args.cloudstack_url
    if args.cloudstack_api_key:
        config.cloudstack_api_key = args.cloudstack_api_key
    if args.cloudstack_secret_key:
        config.cloudstack_secret_key = args.cloudstack_secret_key
    if args.ssl_cert:
        config.agent_ssl_cert = args.ssl_cert
    if args.ssl_key:
        config.agent_ssl_key = args.ssl_key
    if args.log_level:
        config.log_level = args.log_level
    
    # Create and return agent
    agent = BackupAgent(config)
    agent.initialize()
    
    return agent


def main():
    """Main entry point."""
    agent = create_agent_from_args()
    agent.start()


if __name__ == '__main__':
    main()
