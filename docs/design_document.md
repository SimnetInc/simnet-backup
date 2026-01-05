# KVM Host-Based Backup Solution Design

This document outlines the design for a KVM host-based backup solution using QEMU/libvirt Dirty Bitmaps and the Backup API, intended for integration with SIMNET's CloudStack-based cloud offering.

## 1. Architecture

The proposed solution follows a modular architecture with three main components:

1.  **Backup Agent**: A daemon running on each KVM host responsible for managing the entire backup and restore lifecycle of virtual machines.
2.  **CloudStack Integration Layer**: A component that bridges the CloudStack control plane with the backup agents, enabling administrators to manage backups through their existing interface.
3.  **QEMU/Libvirt**: The underlying virtualization and storage management technologies that provide the core functionalities for incremental backups.

### 1.1. High-Level Diagram

```mermaid
graph TD
    subgraph CloudStack UI/API
        A[Control Plane] --> B{Backup/Restore Commands}
    end

    subgraph KVM Host
        C[CloudStack Integration Layer] --> D[Backup Agent]
        D --> E{libvirt API}
        E --> F[QEMU/KVM]
        F --> G[(VM Disks)]
    end

    B --> C
```

### 1.2. Component Responsibilities

| Component                      | Responsibilities                                                                                                                                                                                                                                                                  |
| ------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **CloudStack Control Plane**   | - Provides the user interface and API for initiating backup and restore operations.<br>- Manages backup policies, schedules, and retention settings.<br>- Stores metadata about backups (e.g., backup chains, timestamps, locations).                                                   |
| **CloudStack Integration Layer** | - Translates CloudStack backup/restore commands into specific instructions for the Backup Agent.<br>- Communicates with the Backup Agent on the appropriate KVM host.<br>- Reports backup status and progress back to the CloudStack control plane.                                                              |
| **Backup Agent**               | - Runs on each KVM host.<br>- Interacts with the libvirt API to manage checkpoints and dirty bitmaps.<br>- Orchestrates the backup process, including full and incremental backups.<br>- Manages the NBD server for data transfer.<br>- Handles the restore process. |
| **Libvirt**                    | - Provides a stable API for managing QEMU/KVM.<br>- Manages checkpoints and dirty bitmaps through its API.<br>- Exposes the `virDomainBackupBegin` API for initiating backup jobs.                                                                                  |
| **QEMU**                       | - Performs the actual block-level operations.<br>- Manages dirty bitmaps in memory and persists them to qcow2 images.<br>- Provides the NBD server for exporting disk data.                                                                                                    |


|

## 2. Backup Workflow

The backup process is designed to be efficient and non-disruptive, leveraging QEMU's dirty bitmap feature to perform incremental backups.

### 2.1. Full Backup

A full backup establishes the baseline for future incremental backups. The process is as follows:

1.  **Initiation**: The CloudStack control plane initiates a full backup for a specific VM.
2.  **Agent Notification**: The CloudStack Integration Layer notifies the Backup Agent on the corresponding KVM host.
3.  **Checkpoint and Bitmap Creation**: The Backup Agent, through the libvirt API, requests the creation of a checkpoint and a dirty bitmap for the VM's disks. This is done atomically using a transaction.
4.  **Backup Job Start**: The Backup Agent calls `virDomainBackupBegin` with `sync: "full"` to start the backup job.
5.  **Data Transfer**: QEMU's NBD server exports the full disk data. The Backup Agent reads the data from the NBD server and streams it to the backup storage location.
6.  **Completion**: Once the data transfer is complete, the Backup Agent finalizes the backup and reports the status to the CloudStack control plane.

### 2.2. Incremental Backup

An incremental backup only copies the data that has changed since the last backup.

1.  **Initiation**: The CloudStack control plane initiates an incremental backup.
2.  **Agent Notification**: The CloudStack Integration Layer notifies the Backup Agent.
3.  **New Bitmap Creation**: The Backup Agent creates a new dirty bitmap.
4.  **Backup Job Start**: The Backup Agent calls `virDomainBackupBegin` with `sync: "incremental"` and specifies the previous bitmap to be used for the backup.
5.  **Data Transfer**: QEMU's NBD server exports only the dirty blocks (as indicated by the bitmap). The Backup Agent reads the incremental data and streams it to the backup storage.
6.  **Bitmap Management**: After the incremental backup is complete, the old bitmap is merged into the new one, and the old one is deleted. This ensures a consistent chain of backups.
7.  **Completion**: The Backup Agent reports the status to the CloudStack control plane.

## 3. Restore Workflow

The restore process allows for the recovery of a VM to a specific point in time.

### 3.1. Full Restore

A full restore recovers the entire VM from a full backup.

1.  **Initiation**: The CloudStack control plane initiates a full restore.
2.  **Agent Notification**: The CloudStack Integration Layer notifies the Backup Agent.
3.  **VM Shutdown**: The Backup Agent shuts down the target VM if it is running.
4.  **Data Transfer**: The Backup Agent retrieves the full backup data from the backup storage and writes it to the VM's disk.
5.  **VM Start**: The Backup Agent starts the VM.
6.  **Completion**: The Backup Agent reports the status to the CloudStack control plane.

### 3.2. Point-in-Time Restore

A point-in-time restore recovers the VM to a specific incremental backup.

1.  **Initiation**: The CloudStack control plane initiates a point-in-time restore, specifying the desired backup.
2.  **Agent Notification**: The CloudStack Integration Layer notifies the Backup Agent.
3.  **VM Shutdown**: The Backup Agent shuts down the target VM.
4.  **Data Reconstruction**: The Backup Agent retrieves the full backup and all subsequent incremental backups up to the desired point in time. It then reconstructs the full disk image by applying the incremental backups in order.
5.  **Data Transfer**: The reconstructed disk image is written to the VM's disk.
6.  **VM Start**: The Backup Agent starts the VM.
7.  **Completion**: The Backup Agent reports the status to the CloudStack control plane.
