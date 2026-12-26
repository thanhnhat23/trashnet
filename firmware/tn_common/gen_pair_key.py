"""Generate one local, shared provisioning key for this pair of firmware builds."""
from pathlib import Path
import secrets

path = Path(__file__).with_name("wifi_pair_key.h")
try:
    with path.open("x", encoding="ascii") as out:
        out.write("static const unsigned char pair_key[32] = {")
        out.write(",".join(map(str, secrets.token_bytes(32))))
        out.write("};\n")
except FileExistsError:
    pass
