#!/bin/bash
#
# SIMNET Backup Agent Installation Script
#
# This script installs the SIMNET Backup Agent on a KVM host.
#

set -e

# Configuration
INSTALL_DIR="/opt/simnet-backup"
CONFIG_DIR="/etc/simnet-backup"
DATA_DIR="/var/lib/simnet-backup"
LOG_DIR="/var/log/simnet-backup"
TEMP_DIR="/var/tmp/simnet-backup"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

log_info() {
    echo -e "${GREEN}[INFO]${NC} $1"
}

log_warn() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# Check if running as root
if [[ $EUID -ne 0 ]]; then
    log_error "This script must be run as root"
    exit 1
fi

# Detect distribution
if [ -f /etc/os-release ]; then
    . /etc/os-release
    DISTRO=$ID
else
    log_error "Cannot detect distribution"
    exit 1
fi

log_info "Installing SIMNET Backup Agent on $DISTRO..."

# Install system dependencies
log_info "Installing system dependencies..."

case $DISTRO in
    ubuntu|debian)
        apt-get update
        apt-get install -y \
            python3 \
            python3-pip \
            python3-venv \
            qemu-utils \
            libvirt-dev \
            pkg-config \
            libnbd-dev \
            nbdkit
        ;;
    centos|rhel|rocky|almalinux)
        dnf install -y \
            python3 \
            python3-pip \
            qemu-img \
            libvirt-devel \
            pkgconfig \
            libnbd-devel \
            nbdkit
        ;;
    *)
        log_error "Unsupported distribution: $DISTRO"
        exit 1
        ;;
esac

# Create directories
log_info "Creating directories..."
mkdir -p $INSTALL_DIR
mkdir -p $CONFIG_DIR
mkdir -p $CONFIG_DIR/ssl
mkdir -p $DATA_DIR
mkdir -p $LOG_DIR
mkdir -p $TEMP_DIR
mkdir -p $TEMP_DIR/nbd

# Create Python virtual environment
log_info "Creating Python virtual environment..."
python3 -m venv $INSTALL_DIR/venv
source $INSTALL_DIR/venv/bin/activate

# Install Python dependencies
log_info "Installing Python dependencies..."
pip install --upgrade pip
pip install wheel

# Install libvirt-python
pip install libvirt-python

# Try to install libnbd (may not be available on all systems)
pip install libnbd || log_warn "libnbd not available, some features may be limited"

# Install the package
log_info "Installing SIMNET Backup Agent..."
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/.."
pip install .

# Create symlinks
log_info "Creating symlinks..."
ln -sf $INSTALL_DIR/venv/bin/simnet-backup /usr/local/bin/simnet-backup
ln -sf $INSTALL_DIR/venv/bin/simnet-backup-agent /usr/local/bin/simnet-backup-agent

# Copy configuration
log_info "Setting up configuration..."
if [ ! -f $CONFIG_DIR/config.json ]; then
    cp config.example.json $CONFIG_DIR/config.json
    chmod 600 $CONFIG_DIR/config.json
    log_info "Created default configuration at $CONFIG_DIR/config.json"
    log_warn "Please edit the configuration file with your settings"
fi

# Install systemd service
log_info "Installing systemd service..."
cp scripts/simnet-backup-agent.service /etc/systemd/system/
systemctl daemon-reload

# Set permissions
log_info "Setting permissions..."
chown -R root:root $CONFIG_DIR
chmod 700 $CONFIG_DIR
chmod 755 $DATA_DIR
chmod 755 $LOG_DIR
chmod 755 $TEMP_DIR

# Generate self-signed SSL certificate if not exists
if [ ! -f $CONFIG_DIR/ssl/cert.pem ]; then
    log_info "Generating self-signed SSL certificate..."
    openssl req -x509 -newkey rsa:4096 \
        -keyout $CONFIG_DIR/ssl/key.pem \
        -out $CONFIG_DIR/ssl/cert.pem \
        -days 365 -nodes \
        -subj "/CN=simnet-backup-agent"
    chmod 600 $CONFIG_DIR/ssl/key.pem
    chmod 644 $CONFIG_DIR/ssl/cert.pem
fi

log_info "Installation complete!"
echo ""
echo "Next steps:"
echo "  1. Edit the configuration file: $CONFIG_DIR/config.json"
echo "  2. Start the agent: systemctl start simnet-backup-agent"
echo "  3. Enable on boot: systemctl enable simnet-backup-agent"
echo ""
echo "CLI usage:"
echo "  simnet-backup --help"
echo "  simnet-backup backup <domain-name>"
echo "  simnet-backup list"
echo "  simnet-backup restore <backup-id>"
