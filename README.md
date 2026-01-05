# SIMNET Backup for KVM/CloudStack

**A host-based backup solution for KVM virtual machines, leveraging QEMU/libvirt dirty bitmaps for efficient incremental backups. Designed for integration with Apache CloudStack.**

This project provides a complete solution for backing up and restoring KVM-based virtual machines. It includes a backup agent that runs on each KVM host, a command-line interface (CLI) for manual operations, and a REST API for integration with cloud orchestration platforms like CloudStack.

## Features

-   **Efficient Incremental Backups**: Utilizes QEMU's dirty bitmap feature to track changed blocks, resulting in fast and storage-efficient incremental backups.
-   **Full and Incremental Backups**: Supports both full and incremental backup types.
-   **Point-in-Time Recovery**: Restore VMs to a specific point in time by applying a chain of incremental backups.
-   **CloudStack Integration**: Designed to integrate with Apache CloudStack, allowing for backup management through the CloudStack UI or API.
-   **Flexible Restore Options**: Restore VMs in-place, as a new VM, or to an alternate location.
-   **Disaster Recovery Ready**: Includes capabilities for replicating backups to a remote site for disaster recovery.
-   **Command-Line Interface**: A powerful CLI for manual backup, restore, and management operations.
-   **REST API**: A simple REST API for programmatic control and integration.

## Architecture

The solution consists of the following components:

-   **Backup Agent (`simnet-backup-agent`)**: A daemon that runs on each KVM host. It communicates with libvirt to manage the backup lifecycle of VMs on that host.
-   **CLI (`simnet-backup`)**: A command-line tool for interacting with the backup agent to perform backups, restores, and other management tasks.
-   **CloudStack Integration Layer**: A component within the backup agent that communicates with the CloudStack API to map CloudStack VMs to libvirt domains and manage backup metadata.

For a detailed architecture overview, please refer to the [design document](docs/design_document.md).

## Getting Started

### Prerequisites

-   A KVM host running a supported Linux distribution (e.g., Ubuntu, CentOS).
-   Python 3.8+.
-   QEMU/KVM and libvirt installed.

### Installation

1.  **Clone the repository**:

    ```bash
    git clone https://github.com/simnet/simnet-backup.git
    cd simnet-backup
    ```

2.  **Run the installation script**:

    The `install.sh` script will install the necessary dependencies, set up the virtual environment, and install the backup agent.

    ```bash
    sudo ./scripts/install.sh
    ```

3.  **Configure the agent**:

    Edit the configuration file at `/etc/simnet-backup/config.json` to match your environment. At a minimum, you should configure the CloudStack API settings if you are using it.

    ```json
    {
      "cloudstack_api_url": "https://your-cloudstack-api-url",
      "cloudstack_api_key": "YOUR_API_KEY",
      "cloudstack_secret_key": "YOUR_SECRET_KEY"
    }
    ```

4.  **Start and enable the agent**:

    ```bash
    sudo systemctl start simnet-backup-agent
    sudo systemctl enable simnet-backup-agent
    ```

## Usage

### Command-Line Interface (CLI)

The `simnet-backup` CLI provides a simple way to manage backups from the command line.

**Create a full backup:**

```bash
simnet-backup backup my-vm-domain
```

**Create an incremental backup:**

```bash
simnet-backup backup my-vm-domain --incremental --parent <parent-backup-id>
```

**List all backups:**

```bash
simnet-backup list
```

**Restore a backup:**

```bash
simnet-backup restore <backup-id>
```

For more options, run `simnet-backup --help`.

### REST API

The backup agent exposes a REST API for integration with other systems. The API is served over HTTPS on port 8443 by default.

**Create a backup:**

```bash
curl -k -X POST https://localhost:8443/api/v1/backup \
     -H "Content-Type: application/json" \
     -d '{"vm_id": "<cloudstack-vm-id>"}'
```

**List backups for a VM:**

```bash
curl -k https://localhost:8443/api/v1/vm/<cloudstack-vm-id>/backups
```

## Development

To set up a development environment, follow these steps:

1.  **Create a virtual environment**:

    ```bash
    python3 -m venv venv
    source venv/bin/activate
    ```

2.  **Install dependencies**:

    ```bash
    pip install -r requirements.txt
    pip install -e .[dev]
    ```

3.  **Run tests**:

    ```bash
    pytest
    ```

## Contributing

Contributions are welcome! Please feel free to submit a pull request or open an issue.

## License

This project is licensed under the Apache License 2.0. See the [LICENSE](LICENSE) file for details.
