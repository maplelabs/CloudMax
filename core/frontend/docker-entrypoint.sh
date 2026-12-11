#!/bin/sh
set -e

echo "Starting frontend container..."
echo "Backend URL: ${BACKEND_URL}"

# Optional, deployment-specific additions to the Content-Security-Policy
# connect-src directive (e.g. a demo VM's IP/hostname). Left empty by
# default so envsubst produces a harmless trailing space, not a broken CSP.
export CSP_CONNECT_SRC_EXTRA="${CSP_CONNECT_SRC_EXTRA:-}"

# Validate files exist
if [ ! -f /etc/nginx/nginx.conf.template ]; then
  echo "ERROR: nginx.conf.template not found"
  exit 1
fi

if [ ! -f /etc/nginx/certs/cert.pem ] || [ ! -f /etc/nginx/certs/key.pem ]; then
  echo "ERROR: TLS certificates not found in /etc/nginx/certs/"
  exit 1
fi

echo "TLS certificates validated"

# Log certificate expiry if available
if command -v openssl >/dev/null 2>&1; then
  CERT_EXPIRY=$(openssl x509 -enddate -noout -in /etc/nginx/certs/cert.pem)
  echo "Certificate expiry: ${CERT_EXPIRY}"
fi

# Substitute environment variables
NGINX_CONFIG=/tmp/nginx.conf
envsubst '${BACKEND_URL} ${CSP_CONNECT_SRC_EXTRA}' < /etc/nginx/nginx.conf.template > "$NGINX_CONFIG"

# Validate and start nginx
nginx -t -c "$NGINX_CONFIG"
echo "Starting nginx..."
exec nginx -c "$NGINX_CONFIG" -g "daemon off;"
