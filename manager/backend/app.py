"""
SIMNET Backup Manager - Backend API

Flask application providing REST API for managing backup agent deployments.
"""

import os
import json
import hmac
import hashlib
import base64
import urllib.parse
import threading
import uuid
from datetime import datetime
from functools import wraps

import requests
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS

app = Flask(__name__, static_folder='../frontend/dist', static_url_path='')
CORS(app)

# Configuration
CLOUDSTACK_API_URL = os.environ.get('CLOUDSTACK_API_URL', '')
CLOUDSTACK_API_KEY = os.environ.get('CLOUDSTACK_API_KEY', '')
CLOUDSTACK_SECRET_KEY = os.environ.get('CLOUDSTACK_SECRET_KEY', '')
SSH_USERNAME = os.environ.get('SSH_USERNAME', 'root')
SSH_KEY_PATH = os.environ.get('SSH_KEY_PATH', '/root/.ssh/id_rsa')
AGENT_PORT = int(os.environ.get('AGENT_PORT', 8443))

# In-memory storage for deployment status (use Redis/DB in production)
deployment_status = {}
agent_status_cache = {}


class CloudStackClient:
    """CloudStack API client with HMAC-SHA1 authentication."""
    
    def __init__(self, api_url: str, api_key: str, secret_key: str):
        self.api_url = api_url.rstrip('/')
        self.api_key = api_key
        self.secret_key = secret_key
    
    def _sign_request(self, params: dict) -> str:
        """Generate HMAC-SHA1 signature for API request."""
        params['apiKey'] = self.api_key
        
        # Sort parameters and create query string
        sorted_params = sorted(params.items(), key=lambda x: x[0].lower())
        query_string = '&'.join(
            f"{k.lower()}={urllib.parse.quote(str(v), safe='').lower()}"
            for k, v in sorted_params
        )
        
        # Generate signature
        signature = hmac.new(
            self.secret_key.encode('utf-8'),
            query_string.encode('utf-8'),
            hashlib.sha1
        ).digest()
        
        return base64.b64encode(signature).decode('utf-8')
    
    def call(self, command: str, **params) -> dict:
        """Make an API call to CloudStack."""
        params['command'] = command
        params['response'] = 'json'
        
        signature = self._sign_request(params)
        params['apiKey'] = self.api_key
        params['signature'] = signature
        
        try:
            response = requests.get(
                f"{self.api_url}/client/api",
                params=params,
                timeout=30,
                verify=True
            )
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            raise Exception(f"CloudStack API error: {str(e)}")


def get_cloudstack_client() -> CloudStackClient:
    """Get configured CloudStack client."""
    if not all([CLOUDSTACK_API_URL, CLOUDSTACK_API_KEY, CLOUDSTACK_SECRET_KEY]):
        raise Exception("CloudStack credentials not configured")
    return CloudStackClient(CLOUDSTACK_API_URL, CLOUDSTACK_API_KEY, CLOUDSTACK_SECRET_KEY)


def check_agent_status(host_ip: str) -> dict:
    """Check if backup agent is running on a host."""
    try:
        response = requests.get(
            f"https://{host_ip}:{AGENT_PORT}/api/v1/health",
            timeout=5,
            verify=False
        )
        if response.status_code == 200:
            data = response.json()
            return {
                'installed': True,
                'running': True,
                'version': data.get('version', 'unknown'),
                'last_check': datetime.utcnow().isoformat()
            }
    except:
        pass
    
    # Try to check if agent is installed but not running
    return {
        'installed': False,
        'running': False,
        'version': None,
        'last_check': datetime.utcnow().isoformat()
    }


def deploy_agent_to_host(host_id: str, host_ip: str, host_name: str):
    """Deploy backup agent to a host via SSH (runs in background thread)."""
    import paramiko
    
    deployment_id = str(uuid.uuid4())
    deployment_status[host_id] = {
        'deployment_id': deployment_id,
        'status': 'in_progress',
        'progress': 0,
        'message': 'Starting deployment...',
        'started_at': datetime.utcnow().isoformat(),
        'completed_at': None,
        'error': None
    }
    
    def run_deployment():
        try:
            # Update progress
            deployment_status[host_id]['progress'] = 10
            deployment_status[host_id]['message'] = 'Connecting to host via SSH...'
            
            # Connect via SSH
            ssh = paramiko.SSHClient()
            ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            
            # Try key-based auth first, then password
            try:
                ssh.connect(
                    host_ip,
                    username=SSH_USERNAME,
                    key_filename=SSH_KEY_PATH,
                    timeout=30
                )
            except Exception as e:
                deployment_status[host_id]['status'] = 'failed'
                deployment_status[host_id]['error'] = f'SSH connection failed: {str(e)}'
                deployment_status[host_id]['completed_at'] = datetime.utcnow().isoformat()
                return
            
            deployment_status[host_id]['progress'] = 20
            deployment_status[host_id]['message'] = 'Installing dependencies...'
            
            # Install dependencies
            commands = [
                'apt-get update -qq || yum update -q -y',
                'apt-get install -y -qq python3 python3-pip python3-venv qemu-utils libvirt-dev || yum install -y python3 python3-pip qemu-img libvirt-devel',
            ]
            
            for cmd in commands:
                stdin, stdout, stderr = ssh.exec_command(cmd, timeout=300)
                exit_status = stdout.channel.recv_exit_status()
            
            deployment_status[host_id]['progress'] = 40
            deployment_status[host_id]['message'] = 'Downloading backup agent...'
            
            # Download and install the agent
            install_commands = [
                'mkdir -p /opt/simnet-backup',
                'cd /opt/simnet-backup && git clone https://github.com/SimnetInc/simnet-backup.git . 2>/dev/null || git pull',
                'python3 -m venv /opt/simnet-backup/venv',
                '/opt/simnet-backup/venv/bin/pip install --upgrade pip',
                '/opt/simnet-backup/venv/bin/pip install -e /opt/simnet-backup',
            ]
            
            deployment_status[host_id]['progress'] = 50
            deployment_status[host_id]['message'] = 'Installing backup agent...'
            
            for i, cmd in enumerate(install_commands):
                stdin, stdout, stderr = ssh.exec_command(cmd, timeout=600)
                exit_status = stdout.channel.recv_exit_status()
                if exit_status != 0 and 'git pull' not in cmd:
                    error_msg = stderr.read().decode()
                    deployment_status[host_id]['status'] = 'failed'
                    deployment_status[host_id]['error'] = f'Command failed: {cmd}\n{error_msg}'
                    deployment_status[host_id]['completed_at'] = datetime.utcnow().isoformat()
                    ssh.close()
                    return
                deployment_status[host_id]['progress'] = 50 + (i + 1) * 8
            
            deployment_status[host_id]['progress'] = 80
            deployment_status[host_id]['message'] = 'Configuring agent...'
            
            # Create configuration directory and file
            config_commands = [
                'mkdir -p /etc/simnet-backup /var/lib/simnet-backup /var/log/simnet-backup /var/tmp/simnet-backup',
                '''cat > /etc/simnet-backup/config.json << 'EOF'
{
  "libvirt_uri": "qemu:///system",
  "backup_base_path": "/var/lib/simnet-backup",
  "agent_port": 8443,
  "log_level": "INFO"
}
EOF''',
                'chmod 600 /etc/simnet-backup/config.json',
                'cp /opt/simnet-backup/scripts/simnet-backup-agent.service /etc/systemd/system/',
                'systemctl daemon-reload',
            ]
            
            for cmd in config_commands:
                stdin, stdout, stderr = ssh.exec_command(cmd, timeout=60)
                stdout.channel.recv_exit_status()
            
            deployment_status[host_id]['progress'] = 90
            deployment_status[host_id]['message'] = 'Starting agent service...'
            
            # Start the agent
            stdin, stdout, stderr = ssh.exec_command(
                'systemctl enable simnet-backup-agent && systemctl restart simnet-backup-agent',
                timeout=60
            )
            exit_status = stdout.channel.recv_exit_status()
            
            ssh.close()
            
            deployment_status[host_id]['progress'] = 100
            deployment_status[host_id]['status'] = 'completed'
            deployment_status[host_id]['message'] = 'Agent deployed successfully'
            deployment_status[host_id]['completed_at'] = datetime.utcnow().isoformat()
            
            # Update agent status cache
            agent_status_cache[host_id] = check_agent_status(host_ip)
            
        except Exception as e:
            deployment_status[host_id]['status'] = 'failed'
            deployment_status[host_id]['error'] = str(e)
            deployment_status[host_id]['completed_at'] = datetime.utcnow().isoformat()
    
    # Run deployment in background thread
    thread = threading.Thread(target=run_deployment)
    thread.daemon = True
    thread.start()
    
    return deployment_id


# API Routes

@app.route('/')
def serve_frontend():
    """Serve the frontend application."""
    return send_from_directory(app.static_folder, 'index.html')


@app.route('/api/v1/health')
def health_check():
    """Health check endpoint."""
    return jsonify({
        'status': 'healthy',
        'timestamp': datetime.utcnow().isoformat(),
        'cloudstack_configured': bool(CLOUDSTACK_API_URL)
    })


@app.route('/api/v1/config', methods=['GET'])
def get_config():
    """Get current configuration status."""
    return jsonify({
        'cloudstack_url': CLOUDSTACK_API_URL or None,
        'cloudstack_configured': bool(CLOUDSTACK_API_URL and CLOUDSTACK_API_KEY),
        'ssh_username': SSH_USERNAME,
        'agent_port': AGENT_PORT
    })


@app.route('/api/v1/config', methods=['POST'])
def update_config():
    """Update configuration (for initial setup)."""
    global CLOUDSTACK_API_URL, CLOUDSTACK_API_KEY, CLOUDSTACK_SECRET_KEY
    
    data = request.json
    if 'cloudstack_url' in data:
        CLOUDSTACK_API_URL = data['cloudstack_url']
    if 'cloudstack_api_key' in data:
        CLOUDSTACK_API_KEY = data['cloudstack_api_key']
    if 'cloudstack_secret_key' in data:
        CLOUDSTACK_SECRET_KEY = data['cloudstack_secret_key']
    
    return jsonify({'status': 'updated'})


@app.route('/api/v1/hosts')
def list_hosts():
    """List all KVM hosts from CloudStack."""
    try:
        client = get_cloudstack_client()
        response = client.call('listHosts', type='Routing', hypervisor='KVM')
        
        hosts = []
        for host in response.get('listhostsresponse', {}).get('host', []):
            host_id = host['id']
            host_ip = host.get('ipaddress', '')
            
            # Get agent status from cache or check
            if host_id not in agent_status_cache:
                agent_status_cache[host_id] = check_agent_status(host_ip)
            
            # Get deployment status if any
            deploy_status = deployment_status.get(host_id)
            
            hosts.append({
                'id': host_id,
                'name': host['name'],
                'ip_address': host_ip,
                'state': host.get('state', 'Unknown'),
                'cluster_name': host.get('clustername', ''),
                'zone_name': host.get('zonename', ''),
                'hypervisor': host.get('hypervisor', 'KVM'),
                'cpu_number': host.get('cpunumber', 0),
                'cpu_speed': host.get('cpuspeed', 0),
                'memory_total': host.get('memorytotal', 0),
                'memory_used': host.get('memoryused', 0),
                'agent_status': agent_status_cache.get(host_id, {}),
                'deployment_status': deploy_status
            })
        
        return jsonify({
            'hosts': hosts,
            'total': len(hosts)
        })
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/v1/hosts/<host_id>')
def get_host(host_id: str):
    """Get details for a specific host."""
    try:
        client = get_cloudstack_client()
        response = client.call('listHosts', id=host_id)
        
        hosts = response.get('listhostsresponse', {}).get('host', [])
        if not hosts:
            return jsonify({'error': 'Host not found'}), 404
        
        host = hosts[0]
        host_ip = host.get('ipaddress', '')
        
        # Refresh agent status
        agent_status_cache[host_id] = check_agent_status(host_ip)
        
        return jsonify({
            'id': host_id,
            'name': host['name'],
            'ip_address': host_ip,
            'state': host.get('state', 'Unknown'),
            'cluster_name': host.get('clustername', ''),
            'zone_name': host.get('zonename', ''),
            'hypervisor': host.get('hypervisor', 'KVM'),
            'cpu_number': host.get('cpunumber', 0),
            'cpu_speed': host.get('cpuspeed', 0),
            'memory_total': host.get('memorytotal', 0),
            'memory_used': host.get('memoryused', 0),
            'agent_status': agent_status_cache.get(host_id, {}),
            'deployment_status': deployment_status.get(host_id)
        })
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/v1/hosts/<host_id>/agent/status')
def get_agent_status(host_id: str):
    """Get agent status for a specific host."""
    try:
        client = get_cloudstack_client()
        response = client.call('listHosts', id=host_id)
        
        hosts = response.get('listhostsresponse', {}).get('host', [])
        if not hosts:
            return jsonify({'error': 'Host not found'}), 404
        
        host_ip = hosts[0].get('ipaddress', '')
        
        # Refresh agent status
        status = check_agent_status(host_ip)
        agent_status_cache[host_id] = status
        
        return jsonify(status)
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/v1/hosts/<host_id>/agent/deploy', methods=['POST'])
def deploy_agent(host_id: str):
    """Deploy backup agent to a host."""
    try:
        # Check if deployment is already in progress
        if host_id in deployment_status:
            current = deployment_status[host_id]
            if current['status'] == 'in_progress':
                return jsonify({
                    'error': 'Deployment already in progress',
                    'deployment_id': current['deployment_id']
                }), 409
        
        # Get host details from CloudStack
        client = get_cloudstack_client()
        response = client.call('listHosts', id=host_id)
        
        hosts = response.get('listhostsresponse', {}).get('host', [])
        if not hosts:
            return jsonify({'error': 'Host not found'}), 404
        
        host = hosts[0]
        host_ip = host.get('ipaddress', '')
        host_name = host.get('name', '')
        
        if not host_ip:
            return jsonify({'error': 'Host IP address not available'}), 400
        
        # Start deployment
        deployment_id = deploy_agent_to_host(host_id, host_ip, host_name)
        
        return jsonify({
            'deployment_id': deployment_id,
            'status': 'started',
            'message': f'Deployment started for host {host_name}'
        })
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/v1/hosts/<host_id>/agent/deployment-status')
def get_deployment_status(host_id: str):
    """Get deployment status for a host."""
    status = deployment_status.get(host_id)
    if not status:
        return jsonify({'error': 'No deployment found for this host'}), 404
    return jsonify(status)


@app.route('/api/v1/deployments')
def list_deployments():
    """List all deployment statuses."""
    return jsonify({
        'deployments': deployment_status,
        'total': len(deployment_status)
    })


@app.route('/api/v1/zones')
def list_zones():
    """List all zones from CloudStack."""
    try:
        client = get_cloudstack_client()
        response = client.call('listZones')
        
        zones = []
        for zone in response.get('listzonesresponse', {}).get('zone', []):
            zones.append({
                'id': zone['id'],
                'name': zone['name'],
                'state': zone.get('allocationstate', 'Unknown')
            })
        
        return jsonify({'zones': zones})
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/v1/clusters')
def list_clusters():
    """List all clusters from CloudStack."""
    try:
        client = get_cloudstack_client()
        response = client.call('listClusters')
        
        clusters = []
        for cluster in response.get('listclustersresponse', {}).get('cluster', []):
            clusters.append({
                'id': cluster['id'],
                'name': cluster['name'],
                'zone_name': cluster.get('zonename', ''),
                'hypervisor': cluster.get('hypervisortype', ''),
                'state': cluster.get('allocationstate', 'Unknown')
            })
        
        return jsonify({'clusters': clusters})
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# Catch-all route for SPA
@app.route('/<path:path>')
def serve_static(path):
    """Serve static files or fall back to index.html for SPA routing."""
    if os.path.exists(os.path.join(app.static_folder, path)):
        return send_from_directory(app.static_folder, path)
    return send_from_directory(app.static_folder, 'index.html')


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)
