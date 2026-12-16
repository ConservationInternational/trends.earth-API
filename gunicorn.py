import logging
import os

bind = "0.0.0.0:3000"
backlog = 2048

worker_class = "gevent"
workers = 2
threads = 1
worker_connections = 1000
timeout = 120
keepalive = 2
max_requests = 1000
max_requests_jitter = 50

spew = False

daemon = False
pidfile = None
umask = 0  # Use system default; container permissions are managed by Docker
user = os.getenv("USER")
group = os.getenv("USER")
tmp_upload_dir = None

errorlog = "-"
loglevel = "info"
accesslog = "-"
access_log_format = '%(h)s %(l)s %(u)s %(t)s "%(r)s" %(s)s %(b)s "%(f)s" "%(a)s"'

proc_name = None

#
# Server hooks
#
#   post_fork - Called just after a worker has been forked.
#
#       A callable that takes a server and worker instance
#       as arguments.
#
#   pre_fork - Called just prior to forking the worker subprocess.
#
#       A callable that accepts the same arguments as after_fork
#
#   pre_exec - Called just prior to forking off a secondary
#       master process during things like config reloading.
#
#       A callable that takes a server instance as the sole argument.
#


class PublicShareAccessFilter(logging.Filter):
    def filter(self, record):
        atoms = record.args
        if isinstance(atoms, dict):
            path = atoms.get("U", "")
            return not path.startswith(
                (
                    "/api/v1/public-shares/s/",
                    "/api/v1/public-shares/tiles/",
                    "/api/v1/data/unbl/",
                )
            )
        return True


def post_fork(server, worker):
    worker.log.access_log.addFilter(PublicShareAccessFilter())
    server.log.info("Worker spawned (pid: %s)", worker.pid)


def pre_fork(server, worker):
    pass


def pre_exec(server):
    server.log.info("Forked child, re-executing.")


def when_ready(server):
    server.log.info("Server is ready. Spawning workers")


def worker_int(worker):
    worker.log.info("worker received INT or QUIT signal")

    ## get traceback info
    import sys
    import threading
    import traceback

    id2name = {th.ident: th.name for th in threading.enumerate()}
    code = []
    for thread_id, stack in sys._current_frames().items():
        code.append(f"\n# Thread: {id2name.get(thread_id, '')}({thread_id})")
        for filename, lineno, name, line in traceback.extract_stack(stack):
            code.append(f'File: "{filename}", line {lineno}, in {name}')
            if line:
                code.append(f"  {line.strip()}")
    worker.log.debug("\n".join(code))


def worker_abort(worker):
    worker.log.info("worker received SIGABRT signal")
