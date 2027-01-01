bind = "0.0.0.0:8000"
workers = 3
timeout = 30
# Longer than the load balancer's 60 s idle timeout, so the ALB never reuses a
# connection that Gunicorn has just closed (which would show up as a 502).
worker_class = "gthread"
threads = 4
keepalive = 65

# Unused, and the service user has no home directory it may write to.
control_socket_disable = True
