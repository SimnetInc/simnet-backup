# SIMNET Backup Manager

A web-based management UI for deploying and managing SIMNET Backup agents across KVM hosts in your CloudStack environment.

## Features

- **Host Discovery**: Automatically lists all KVM hosts from CloudStack
- **Agent Status Monitoring**: Shows real-time status of backup agents on each host
- **One-Click Deployment**: Deploy backup agents to hosts with a single click
- **Progress Tracking**: Real-time deployment progress with detailed status updates
- **Search & Filter**: Easily find hosts by name, zone, or agent status

## Quick Start

### Using Docker Compose (Recommended)

1. Create a `.env` file with your CloudStack credentials:

```bash
CLOUDSTACK_API_URL=https://your-cloudstack-url/client/api
CLOUDSTACK_API_KEY=your-api-key
CLOUDSTACK_SECRET_KEY=your-secret-key
SSH_KEY_PATH=/path/to/your/ssh/private/key
```

2. Start the manager:

```bash
cd manager
docker-compose up -d
```

3. Access the UI at `http://localhost:5000`

### Manual Installation

1. Install Python dependencies:

```bash
cd manager/backend
pip install -r requirements.txt
```

2. Set environment variables:

```bash
export CLOUDSTACK_API_URL=https://your-cloudstack-url/client/api
export CLOUDSTACK_API_KEY=your-api-key
export CLOUDSTACK_SECRET_KEY=your-secret-key
export SSH_KEY_PATH=/path/to/your/ssh/private/key
```

3. Run the application:

```bash
python app.py
```

4. Access the UI at `http://localhost:5000`

## Configuration

The manager can be configured via environment variables or through the web UI:

| Variable | Description | Default |
|----------|-------------|---------|
| `CLOUDSTACK_API_URL` | CloudStack API endpoint | - |
| `CLOUDSTACK_API_KEY` | CloudStack API key | - |
| `CLOUDSTACK_SECRET_KEY` | CloudStack secret key | - |
| `SSH_USERNAME` | SSH username for host access | `root` |
| `SSH_KEY_PATH` | Path to SSH private key | `/root/.ssh/id_rsa` |
| `AGENT_PORT` | Port for backup agent health checks | `8443` |

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/v1/health` | GET | Health check |
| `/api/v1/config` | GET/POST | Get or update configuration |
| `/api/v1/hosts` | GET | List all KVM hosts |
| `/api/v1/hosts/<id>` | GET | Get host details |
| `/api/v1/hosts/<id>/agent/status` | GET | Get agent status |
| `/api/v1/hosts/<id>/agent/deploy` | POST | Deploy agent to host |
| `/api/v1/hosts/<id>/agent/deployment-status` | GET | Get deployment progress |
| `/api/v1/zones` | GET | List CloudStack zones |
| `/api/v1/clusters` | GET | List CloudStack clusters |

## SSH Key Setup

For agent deployment to work, the manager needs SSH access to KVM hosts. You can either:

1. **Use CloudStack's existing SSH keys**: CloudStack typically has SSH access to all managed hosts
2. **Configure dedicated SSH keys**: Generate a key pair and distribute the public key to all hosts

```bash
# Generate SSH key
ssh-keygen -t ed25519 -f ~/.ssh/simnet_backup_manager -N ""

# Copy to hosts (or use CloudStack to distribute)
ssh-copy-id -i ~/.ssh/simnet_backup_manager.pub root@kvm-host
```

## Security Considerations

- Store CloudStack credentials securely (use secrets management in production)
- Use HTTPS in production (configure a reverse proxy like nginx)
- Restrict network access to the manager UI
- Use dedicated CloudStack API keys with minimal required permissions

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    SIMNET Backup Manager                     │
│  ┌─────────────────┐         ┌─────────────────────────────┐│
│  │   Frontend UI   │ ──────▶ │      Backend API (Flask)    ││
│  │   (Vue.js)      │         │                             ││
│  └─────────────────┘         └──────────┬──────────────────┘│
└─────────────────────────────────────────┼───────────────────┘
                                          │
                    ┌─────────────────────┼─────────────────────┐
                    │                     │                     │
                    ▼                     ▼                     ▼
           ┌───────────────┐    ┌───────────────┐    ┌───────────────┐
           │  CloudStack   │    │   KVM Host    │    │   KVM Host    │
           │     API       │    │  (via SSH)    │    │  (via SSH)    │
           └───────────────┘    └───────────────┘    └───────────────┘
```

## License

Apache License 2.0
