"""Load the local .env into a Kyma Secret without printing credential values."""
import argparse
import json
import re
import subprocess
from pathlib import Path
from dotenv import dotenv_values

KEYS = (
    'AICORE_CLIENT_ID',
    'AICORE_CLIENT_SECRET',
    'AICORE_AUTH_URL',
    'AICORE_BASE_URL',
    'AICORE_RESOURCE_GROUP',
    'AICORE_DEPLOYMENT_ID',
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('namespace')
    args = parser.parse_args()
    if not re.fullmatch(r'[a-z0-9]([-a-z0-9]*[a-z0-9])?', args.namespace):
        parser.error('Use a valid Kubernetes namespace name.')

    env_path = Path(__file__).resolve().parents[2] / '.env'
    values = dotenv_values(env_path)
    missing = [key for key in KEYS if not values.get(key)]
    if missing:
        parser.error('Missing SAP AI Core settings: ' + ', '.join(missing))

    secret = {
        'apiVersion': 'v1',
        'kind': 'Secret',
        'metadata': {'name': 'tax-agent-aicore', 'namespace': args.namespace},
        'type': 'Opaque',
        'stringData': {key: values[key] for key in KEYS},
    }
    result = subprocess.run(
        ['kubectl', 'apply', '-f', '-'],
        input=json.dumps(secret), text=True, capture_output=True,
    )
    if result.returncode:
        raise SystemExit('Could not apply the SAP AI Core Secret. Check kubectl access to the namespace.')
    print('Configured SAP AI Core Secret in ' + args.namespace)


if __name__ == '__main__':
    main()
