# Source this before running oddish in a cloud session:  . scripts/oddish/env.sh
# The session proxy authenticates every request to the API host, so the key below is a placeholder that the
# proxy replaces. Never put a real key here. On a personal machine, export your own ODDISH_API_KEY instead
# and leave ODDISH_API_URL unset.
export ODDISH_API_URL="${ODDISH_API_URL:-https://abundant-ai--api.modal.run}"
export ODDISH_API_KEY="${ODDISH_API_KEY:-placeholder-replaced-by-session-proxy}"
export PATH="$HOME/.local/bin:$PATH"
