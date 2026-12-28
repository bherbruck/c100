"""Optional system OpenSSL 3 adapter. Private disposable CA, no remote requests."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DRIVER = Path(sys.argv[1] if len(sys.argv)>1 else ROOT/"build/c100").resolve()
CC = os.environ.get("CC") or "cc"
FLAGS = ["-std=c99", "-Wall", "-Wextra", "-Wpedantic", "-Werror", "-DC100_NET_OPENSSL"]
if os.environ.get("C100_NETWORK_SANITIZE") == "1":
    FLAGS += ["-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-g", "-no-pie"]
    os.environ.update(ASAN_OPTIONS="detect_leaks=1:halt_on_error=1", UBSAN_OPTIONS="halt_on_error=1")


def openssl(*args):
    subprocess.run(["openssl", *args], cwd=work, check=True, timeout=30,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)


with tempfile.TemporaryDirectory(prefix="C100 TLS $ ") as folder:
    work = Path(folder).resolve()
    key = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-noenc"]
    for name in ("root", "untrusted"):
        openssl("req", "-x509", *key, "-days", "1", "-subj", f"/CN=Test {name}",
                "-addext", "basicConstraints=critical,CA:TRUE", "-keyout", name+".key",
                "-out", name+".pem")
    openssl("req", "-new", *key, "-subj", "/CN=other.test", "-keyout", "server.key",
            "-out", "request.pem")
    (work/"extensions").write_text("basicConstraints=critical,CA:FALSE\n"
                                   "extendedKeyUsage=serverAuth\n"
                                   "subjectAltName=DNS:localhost,IP:127.0.0.1\n")
    openssl("x509", "-req", "-in", "request.pem", "-CA", "root.pem", "-CAkey", "root.key",
            "-set_serial", "7", "-extfile", "extensions", "-days", "1", "-out", "server.pem")
    (work/"store").mkdir()
    env = dict(os.environ, SSL_CERT_FILE=str(work/"root.pem"), SSL_CERT_DIR=str(work/"store"))
    for level in ("0", "2"):
        subprocess.run([DRIVER, "build", "examples/network/reply.c100", "--freestanding",
                        "--opt", level, "-o", work/"reply.o"], cwd=ROOT, check=True, timeout=60)
        subprocess.run([CC, *FLAGS, "-O"+level, "runtime/network.c", "runtime/network_filter.c",
                        "tools/test_network_tls.c", work/"reply.o", "-lssl", "-lcrypto",
                        "-o", work/"host"], cwd=ROOT, check=True, timeout=60)
        for protocol in ("TLSv1.2", "TLSv1.3"):
            config = work/"openssl.cnf"
            config.write_text("openssl_conf = init\n[init]\nssl_conf = settings\n"
                              "[settings]\nsystem_default = policy\n[policy]\n"
                              f"MinProtocol = {protocol}\nMaxProtocol = {protocol}\n")
            subprocess.run([work/"host", "root.pem", "untrusted.pem", "server.pem", "server.key",
                            "untrusted.key", protocol], cwd=work, env=dict(env, OPENSSL_CONF=str(config)),
                           check=True, timeout=60)
