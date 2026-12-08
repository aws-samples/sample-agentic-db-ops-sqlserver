#!/bin/bash
# Compatibility shim for older workshop bootstraps that call start_benchmark.sh.
# Load no longer starts automatically; this only runs the TravelHub setup.
# Start and stop load from the ReefShark console.
exec "$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )/setup_travelhub.sh"
