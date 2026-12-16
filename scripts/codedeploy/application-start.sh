#!/bin/bash
# ============================================================================
# ApplicationStart Hook - Start the application
# ============================================================================
# This script starts the Docker services using docker stack deploy.
# It handles database migrations and ensures all services are running.
# ============================================================================

set -e

# Source common functions and configuration
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/common.sh"

log_info "ApplicationStart hook started"

# Check if this node is the swarm leader - only leader should run stack deploy
check_swarm_leader_or_skip

# Detect environment
ENVIRONMENT=$(detect_environment)
log_info "Detected environment: $ENVIRONMENT"

# Set variables
APP_DIR=$(get_app_directory "$ENVIRONMENT")
STACK_NAME=$(get_stack_name "$ENVIRONMENT")
COMPOSE_FILE=$(get_compose_file "$ENVIRONMENT")

cd "$APP_DIR"
log_info "Working directory: $APP_DIR"
log_info "Stack name: $STACK_NAME"
log_info "Compose file: $COMPOSE_FILE"

# ============================================================================
# Load Environment Variables
# ============================================================================

ENV_FILE=$(get_env_file "$ENVIRONMENT")
log_info "Loading environment variables from $ENV_FILE"
# Use safe_source_env to handle special characters (# & etc) in values
# This reads line-by-line instead of bash 'source' which interprets special chars
if ! safe_source_env "$ENV_FILE"; then
    log_error "Failed to load environment file: $ENV_FILE"
    exit 1
fi

# Export Docker registry for compose
export DOCKER_REGISTRY="$ECR_REGISTRY"

# ============================================================================
# Login to ECR (refresh credentials before stack deploy)
# ============================================================================
# ECR tokens expire after 12 hours. We need fresh credentials on the node
# running docker stack deploy so --with-registry-auth can pass them to workers.

if [ -n "$ECR_REGISTRY" ]; then
    log_info "Refreshing ECR credentials before stack deploy..."
    ecr_login "$ECR_REGISTRY" || {
        log_error "Failed to refresh ECR credentials"
        exit 1
    }
else
    log_warning "ECR_REGISTRY not set, skipping ECR login"
fi

# ============================================================================
# Verify Compose File
# ============================================================================

if [ ! -f "$COMPOSE_FILE" ]; then
    log_error "Compose file not found: $COMPOSE_FILE"
    log_error "Available files:"
    ls -la "$APP_DIR"/*.yml 2>/dev/null || echo "No .yml files found"
    exit 1
fi

COMPOSE_ARGS=(-c "$COMPOSE_FILE")
if [ "${UNBL_ENABLED:-false}" = "true" ]; then
    if [ ! -f docker-compose.unbl.yml ] || [ ! -s unbl-api-key ] || [ -z "${UNBL_API_KEY_SECRET_NAME:-}" ]; then
        log_error "UNBL is enabled but its overlay, key file, or secret name is missing"
        exit 1
    fi
    if ! docker secret inspect "$UNBL_API_KEY_SECRET_NAME" > /dev/null 2>&1; then
        docker secret create "$UNBL_API_KEY_SECRET_NAME" unbl-api-key > /dev/null
    fi
    COMPOSE_ARGS+=(-c docker-compose.unbl.yml)
    log_info "Including API-only UNBL secret overlay"
fi
PUBLIC_SHARES_OVERLAY="docker-compose.public-shares.yml"
PUBLIC_SHARES_MARTIN_CONFIG="config/public-shares/martin.yaml"

if [ "${PUBLIC_SHARES_INFRA_ENABLED:-false}" = "true" ]; then
    if [ -f "$PUBLIC_SHARES_OVERLAY" ] && [ -f "$PUBLIC_SHARES_MARTIN_CONFIG" ]; then
        for required in PUBLIC_VIEWER_IMAGE PUBLIC_VIEWER_GATEWAY_IMAGE PUBLIC_SHARES_S3_BUCKET \
            PUBLIC_SHARES_MARTIN_AWS_ACCESS_KEY_ID PUBLIC_SHARES_MARTIN_AWS_SECRET_ACCESS_KEY; do
            if [ -z "${!required:-}" ]; then
                log_error "PUBLIC_SHARES_INFRA_ENABLED=true but $required is not set"
                exit 1
            fi
        done
        # Swarm configs are immutable, so give each Martin config revision a unique name.
        MARTIN_CONFIG_HASH=$(sha256sum "$PUBLIC_SHARES_MARTIN_CONFIG" | cut -c1-12)
        export PUBLIC_SHARES_MARTIN_CONFIG_NAME="${STACK_NAME}_public_share_martin_${MARTIN_CONFIG_HASH}"
        COMPOSE_ARGS+=(-c "$PUBLIC_SHARES_OVERLAY")
        log_info "Including public-share viewer/Martin overlay"
    else
        log_warning "PUBLIC_SHARES_INFRA_ENABLED=true but the overlay is absent from this bundle; leaving existing share services unchanged"
    fi
fi

log_info "Validating compose file..."
COMPOSE_CONFIG_ARGS=()
for ((i = 1; i < ${#COMPOSE_ARGS[@]}; i += 2)); do
    COMPOSE_CONFIG_ARGS+=(-f "${COMPOSE_ARGS[$i]}")
done
if ! docker compose "${COMPOSE_CONFIG_ARGS[@]}" config > /dev/null 2>&1; then
    log_warning "Compose file validation warning (may be expected for swarm mode)"
fi

# ============================================================================
# Check for Active Execution Services
# ============================================================================

ACTIVE_EXECUTIONS=$(docker service ls --filter "name=execution-" --format "{{.Name}}" 2>/dev/null | wc -l)
if [ "$ACTIVE_EXECUTIONS" -gt 0 ]; then
    log_warning "Found $ACTIVE_EXECUTIONS active execution services"
    log_info "Using rolling update to preserve running executions"
    docker service ls --filter "name=execution-" --format "table {{.Name}}\t{{.Replicas}}\t{{.Image}}"
fi

# ============================================================================
# Stack Health Check - Detect and Recover from Bad State
# ============================================================================
# Docker Swarm can get into a bad state where networks exist but tasks are
# stuck in "New" state with no node assigned. This happens when:
#   - Previous deployment failed mid-way
#   - Network prune removed overlay networks
#   - Docker daemon was restarted unexpectedly
# 
# Detection: Check if stack exists but networks are missing or services are stuck
# Recovery: Remove the stack completely and redeploy fresh
# ============================================================================

log_info "Checking stack health before deployment..."

# Check if stack exists
STACK_EXISTS=$(docker stack ls --format "{{.Name}}" 2>/dev/null | grep -c "^${STACK_NAME}$" || echo "0")

if [ "$STACK_EXISTS" -gt 0 ]; then
    log_info "Stack $STACK_NAME exists, checking health..."
    
    # Check networks
    if ! check_stack_networks "$STACK_NAME"; then
        log_warning "Stack networks are unhealthy, initiating recovery..."
        recover_stack "$STACK_NAME" "$COMPOSE_FILE"
    fi
    
    # Check for stuck services
    if ! check_for_stuck_services "$STACK_NAME"; then
        log_warning "Found stuck services, initiating recovery..."
        recover_stack "$STACK_NAME" "$COMPOSE_FILE"
    fi
else
    log_info "Stack $STACK_NAME does not exist, will create fresh"
fi

# ============================================================================
# Deploy Stack
# ============================================================================

log_info "Deploying stack: $STACK_NAME"

# Deploy with retry logic
MAX_ATTEMPTS=3
ATTEMPT=1

while [ $ATTEMPT -le $MAX_ATTEMPTS ]; do
    log_info "Stack deploy attempt $ATTEMPT/$MAX_ATTEMPTS..."
    
    if docker stack deploy \
        "${COMPOSE_ARGS[@]}" \
        --with-registry-auth \
        --resolve-image always \
        "$STACK_NAME"; then
        log_success "Stack deploy command succeeded"
        break
    else
        log_warning "Stack deploy failed on attempt $ATTEMPT"
        if [ $ATTEMPT -ge $MAX_ATTEMPTS ]; then
            log_error "Stack deploy failed after $MAX_ATTEMPTS attempts"
            exit 1
        fi
        sleep 10
        ATTEMPT=$((ATTEMPT + 1))
    fi
done

# ============================================================================
# Wait for Services to Start
# ============================================================================

log_info "Waiting for services to initialize..."
sleep 15

# Monitor service status
log_info "Current service status:"
docker service ls --filter "name=${STACK_NAME}_" --format "table {{.Name}}\t{{.Replicas}}\t{{.Image}}"

# Wait for services to reach desired state
MAX_WAIT=180
WAIT_TIME=0

# Function to check if a service is ready (current replicas == desired replicas)
is_service_ready() {
    local replicas="$1"
    # Check if replicas format is valid (e.g., "2/2", "4/4", "0/1")
    if echo "$replicas" | grep -qE "^[0-9]+/[0-9]+$"; then
        local current="${replicas%/*}"
        local desired="${replicas#*/}"
        [ "$current" = "$desired" ] && [ "$desired" != "0" ]
    else
        return 1
    fi
}

while [ $WAIT_TIME -lt $MAX_WAIT ]; do
    # Get list of services that are not ready (excluding migrate which starts later and exits after completion)
    NOT_READY_SERVICES=""
    while IFS= read -r line; do
        [ -z "$line" ] && continue
        service_name=$(echo "$line" | awk '{print $1}')
        replicas=$(echo "$line" | awk '{print $2}')
        # Skip migrate service
        echo "$service_name" | grep -q "_migrate" && continue
        # Check if service is ready
        if ! is_service_ready "$replicas"; then
            NOT_READY_SERVICES="${NOT_READY_SERVICES}${line}\n"
        fi
    done < <(docker service ls --filter "name=${STACK_NAME}_" --format "{{.Name}} {{.Replicas}}" 2>/dev/null)
    
    # Check if all required services are running (empty string means all ready)
    if [ -z "$NOT_READY_SERVICES" ]; then
        log_success "All required services are running"
        break
    fi
    
    log_info "Waiting for services... ($WAIT_TIME/$MAX_WAIT seconds)"
    # Show status but exclude migrate to avoid confusion
    docker service ls --filter "name=${STACK_NAME}_" --format "table {{.Name}}\t{{.Replicas}}" | grep -v "_migrate"
    
    sleep 10
    WAIT_TIME=$((WAIT_TIME + 10))
done

if [ $WAIT_TIME -ge $MAX_WAIT ]; then
    log_error "DEPLOYMENT FAILED: Services did not start within $MAX_WAIT seconds"
    log_error "The following services are not ready:"
    # Show services that are not ready using the same logic as above
    while IFS= read -r line; do
        [ -z "$line" ] && continue
        service_name=$(echo "$line" | awk '{print $1}')
        replicas=$(echo "$line" | awk '{print $2}')
        echo "$service_name" | grep -q "_migrate" && continue
        if ! is_service_ready "$replicas"; then
            echo "$line"
        fi
    done < <(docker service ls --filter "name=${STACK_NAME}_" --format "{{.Name}} {{.Replicas}}" 2>/dev/null)
    log_info "Checking service logs for failed services..."
    for service in $(docker service ls --filter "name=${STACK_NAME}_" --format "{{.Name}}" 2>/dev/null | grep -v "_migrate"); do
        REPLICAS=$(docker service ls --filter "name=$service" --format "{{.Replicas}}" 2>/dev/null)
        if ! is_service_ready "$REPLICAS"; then
            log_error "Service $service failed to start (Replicas: $REPLICAS)"
            log_info "Last 20 lines of logs for $service:"
            docker service logs --tail 20 "$service" 2>&1 || true
        fi
    done
    exit 1
fi

# ============================================================================
# Wait for Database Migration
# ============================================================================

log_info "Checking migration service status..."
MAX_MIGRATE_WAIT=300
MIGRATE_WAIT=0

while [ $MIGRATE_WAIT -lt $MAX_MIGRATE_WAIT ]; do
    MIGRATE_STATUS=$(docker service ps "${STACK_NAME}_migrate" \
        --format "{{.CurrentState}}" --no-trunc 2>/dev/null | head -1)
    
    if echo "$MIGRATE_STATUS" | grep -q "Complete"; then
        log_success "Database migrations completed successfully"
        break
    elif echo "$MIGRATE_STATUS" | grep -q "Failed\|Rejected"; then
        log_error "Database migration failed!"
        log_error "Status: $MIGRATE_STATUS"
        log_info "Migration service logs:"
        docker service logs --tail 50 "${STACK_NAME}_migrate" 2>/dev/null || true
        exit 1
    else
        log_info "Waiting for migrations... ($MIGRATE_WAIT/$MAX_MIGRATE_WAIT seconds)"
        log_info "Current status: $MIGRATE_STATUS"
        sleep 10
        MIGRATE_WAIT=$((MIGRATE_WAIT + 10))
    fi
done

if [ $MIGRATE_WAIT -ge $MAX_MIGRATE_WAIT ]; then
    log_warning "Migration did not complete within timeout, checking status..."
    docker service logs --tail 20 "${STACK_NAME}_migrate" 2>/dev/null || true
fi

# ============================================================================
# Final Service Status
# ============================================================================

log_info "Final service status:"
docker service ls --filter "name=${STACK_NAME}_" --format "table {{.Name}}\t{{.Replicas}}\t{{.Image}}"

log_success "ApplicationStart hook completed"
exit 0
