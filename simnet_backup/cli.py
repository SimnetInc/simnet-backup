"""
SIMNET Backup Agent - Command Line Interface

This module provides a CLI for backup operations.
"""

import os
import sys
import json
import argparse
from datetime import datetime
from typing import Optional

from .config import BackupConfig
from .backup import BackupManager, BackupType
from .restore import RestoreManager, RestoreMode


def format_size(size_bytes: int) -> str:
    """Format size in human-readable format."""
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size_bytes < 1024:
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.2f} PB"


def format_datetime(dt_str: str) -> str:
    """Format datetime string."""
    try:
        dt = datetime.fromisoformat(dt_str)
        return dt.strftime('%Y-%m-%d %H:%M:%S')
    except:
        return dt_str


def progress_callback(progress: float, message: str):
    """Print progress to stdout."""
    bar_length = 40
    filled = int(bar_length * progress / 100)
    bar = '=' * filled + '-' * (bar_length - filled)
    print(f"\r[{bar}] {progress:.1f}% - {message}", end='', flush=True)
    if progress >= 100:
        print()


def cmd_backup(args, config: BackupConfig):
    """Handle backup command."""
    backup_manager = BackupManager(config)
    
    # Determine backup type
    backup_type = BackupType.FULL
    if args.incremental:
        backup_type = BackupType.INCREMENTAL
    elif args.differential:
        backup_type = BackupType.DIFFERENTIAL
    
    # Parse disks if specified
    disks = None
    if args.disks:
        disks = [d.strip() for d in args.disks.split(',')]
    
    print(f"Starting {backup_type.value} backup for {args.domain}...")
    
    try:
        metadata = backup_manager.create_backup(
            domain_name=args.domain,
            backup_type=backup_type,
            parent_backup_id=args.parent,
            disks=disks,
            progress_callback=progress_callback if not args.quiet else None
        )
        
        print(f"\nBackup completed successfully!")
        print(f"  Backup ID: {metadata.backup_id}")
        print(f"  Type: {metadata.backup_type}")
        print(f"  Size: {format_size(metadata.total_size_bytes)}")
        print(f"  Disks: {len(metadata.disks)}")
        
        if args.json:
            print(json.dumps(metadata.to_dict(), indent=2))
            
    except Exception as e:
        print(f"\nBackup failed: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_restore(args, config: BackupConfig):
    """Handle restore command."""
    restore_manager = RestoreManager(config)
    
    # Determine restore mode
    mode = RestoreMode.IN_PLACE
    if args.new_vm:
        mode = RestoreMode.NEW_VM
    elif args.alternate:
        mode = RestoreMode.ALTERNATE
    
    print(f"Starting restore from backup {args.backup_id}...")
    
    try:
        result = restore_manager.restore_backup(
            backup_id=args.backup_id,
            mode=mode,
            target_domain_name=args.name,
            progress_callback=progress_callback if not args.quiet else None
        )
        
        print(f"\nRestore completed successfully!")
        print(f"  Restore ID: {result.restore_id}")
        print(f"  Domain: {result.domain_name}")
        print(f"  Disks restored: {len(result.restored_disks)}")
        
        if args.json:
            print(json.dumps(result.to_dict(), indent=2))
            
    except Exception as e:
        print(f"\nRestore failed: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_list(args, config: BackupConfig):
    """Handle list command."""
    backup_manager = BackupManager(config)
    
    backups = backup_manager.list_backups(args.domain)
    
    if not backups:
        print("No backups found.")
        return
    
    if args.json:
        print(json.dumps([b.to_dict() for b in backups], indent=2))
        return
    
    # Print table header
    print(f"{'Backup ID':<40} {'Domain':<20} {'Type':<12} {'Size':<12} {'Created':<20} {'Status':<10}")
    print("-" * 120)
    
    for backup in backups:
        print(f"{backup.backup_id:<40} "
              f"{backup.domain_name:<20} "
              f"{backup.backup_type:<12} "
              f"{format_size(backup.total_size_bytes):<12} "
              f"{format_datetime(backup.created_at):<20} "
              f"{backup.status:<10}")


def cmd_info(args, config: BackupConfig):
    """Handle info command."""
    backup_manager = BackupManager(config)
    
    backup = backup_manager.get_backup(args.backup_id)
    
    if not backup:
        print(f"Backup {args.backup_id} not found.", file=sys.stderr)
        sys.exit(1)
    
    if args.json:
        print(json.dumps(backup.to_dict(), indent=2))
        return
    
    print(f"Backup Information")
    print(f"==================")
    print(f"  Backup ID:     {backup.backup_id}")
    print(f"  Domain:        {backup.domain_name}")
    print(f"  Domain UUID:   {backup.domain_uuid}")
    print(f"  Type:          {backup.backup_type}")
    print(f"  Status:        {backup.status}")
    print(f"  Created:       {format_datetime(backup.created_at)}")
    print(f"  Completed:     {format_datetime(backup.completed_at) if backup.completed_at else 'N/A'}")
    print(f"  Total Size:    {format_size(backup.total_size_bytes)}")
    print(f"  Parent:        {backup.parent_backup_id or 'None'}")
    print(f"  Checkpoint:    {backup.checkpoint_name or 'None'}")
    
    print(f"\nDisks:")
    for disk in backup.disks:
        print(f"  - {disk['target']}: {format_size(disk['size_bytes'])}")
        print(f"    Path: {disk['backup_path']}")
        if disk.get('checksum'):
            print(f"    Checksum: {disk['checksum'][:16]}...")


def cmd_delete(args, config: BackupConfig):
    """Handle delete command."""
    backup_manager = BackupManager(config)
    
    if not args.force:
        confirm = input(f"Are you sure you want to delete backup {args.backup_id}? [y/N] ")
        if confirm.lower() != 'y':
            print("Cancelled.")
            return
    
    try:
        backup_manager.delete_backup(args.backup_id)
        print(f"Backup {args.backup_id} deleted successfully.")
    except Exception as e:
        print(f"Failed to delete backup: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_chain(args, config: BackupConfig):
    """Handle chain command."""
    backup_manager = BackupManager(config)
    
    chain = backup_manager.get_backup_chain(args.backup_id)
    
    if not chain:
        print(f"No backup chain found for {args.backup_id}.", file=sys.stderr)
        sys.exit(1)
    
    if args.json:
        print(json.dumps([b.to_dict() for b in chain], indent=2))
        return
    
    print(f"Backup Chain ({len(chain)} backup(s))")
    print("=" * 80)
    
    for i, backup in enumerate(chain):
        prefix = "└── " if i == len(chain) - 1 else "├── "
        print(f"{prefix}{backup.backup_id}")
        print(f"    Type: {backup.backup_type}, Size: {format_size(backup.total_size_bytes)}")
        print(f"    Created: {format_datetime(backup.created_at)}")


def main():
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        description='SIMNET Backup Agent CLI',
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    
    parser.add_argument(
        '-c', '--config',
        help='Path to configuration file',
        default='/etc/simnet-backup/config.json'
    )
    
    parser.add_argument(
        '--backup-path',
        help='Base path for backups',
        default='/var/lib/simnet-backup'
    )
    
    parser.add_argument(
        '--libvirt-uri',
        help='Libvirt connection URI',
        default='qemu:///system'
    )
    
    subparsers = parser.add_subparsers(dest='command', help='Commands')
    
    # Backup command
    backup_parser = subparsers.add_parser('backup', help='Create a backup')
    backup_parser.add_argument('domain', help='Domain name to backup')
    backup_parser.add_argument('--incremental', '-i', action='store_true',
                               help='Create incremental backup')
    backup_parser.add_argument('--differential', '-d', action='store_true',
                               help='Create differential backup')
    backup_parser.add_argument('--parent', '-p', help='Parent backup ID for incremental')
    backup_parser.add_argument('--disks', help='Comma-separated list of disk targets')
    backup_parser.add_argument('--quiet', '-q', action='store_true',
                               help='Suppress progress output')
    backup_parser.add_argument('--json', '-j', action='store_true',
                               help='Output in JSON format')
    
    # Restore command
    restore_parser = subparsers.add_parser('restore', help='Restore from backup')
    restore_parser.add_argument('backup_id', help='Backup ID to restore')
    restore_parser.add_argument('--new-vm', '-n', action='store_true',
                                help='Create new VM instead of in-place restore')
    restore_parser.add_argument('--alternate', '-a', action='store_true',
                                help='Restore to alternate location')
    restore_parser.add_argument('--name', help='Name for new VM')
    restore_parser.add_argument('--quiet', '-q', action='store_true',
                                help='Suppress progress output')
    restore_parser.add_argument('--json', '-j', action='store_true',
                                help='Output in JSON format')
    
    # List command
    list_parser = subparsers.add_parser('list', help='List backups')
    list_parser.add_argument('--domain', '-d', help='Filter by domain name')
    list_parser.add_argument('--json', '-j', action='store_true',
                             help='Output in JSON format')
    
    # Info command
    info_parser = subparsers.add_parser('info', help='Show backup information')
    info_parser.add_argument('backup_id', help='Backup ID')
    info_parser.add_argument('--json', '-j', action='store_true',
                             help='Output in JSON format')
    
    # Delete command
    delete_parser = subparsers.add_parser('delete', help='Delete a backup')
    delete_parser.add_argument('backup_id', help='Backup ID to delete')
    delete_parser.add_argument('--force', '-f', action='store_true',
                               help='Skip confirmation')
    
    # Chain command
    chain_parser = subparsers.add_parser('chain', help='Show backup chain')
    chain_parser.add_argument('backup_id', help='Backup ID')
    chain_parser.add_argument('--json', '-j', action='store_true',
                              help='Output in JSON format')
    
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        sys.exit(1)
    
    # Load or create config
    if os.path.exists(args.config):
        config = BackupConfig.from_file(args.config)
    else:
        config = BackupConfig()
    
    # Override with command line arguments
    if args.backup_path:
        config.backup_base_path = args.backup_path
    if args.libvirt_uri:
        config.libvirt_uri = args.libvirt_uri
    
    # Execute command
    commands = {
        'backup': cmd_backup,
        'restore': cmd_restore,
        'list': cmd_list,
        'info': cmd_info,
        'delete': cmd_delete,
        'chain': cmd_chain,
    }
    
    commands[args.command](args, config)


if __name__ == '__main__':
    main()
