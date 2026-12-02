import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SERVICE_DIR = os.path.dirname(HERE)
ROOT = HERE
while not os.path.isdir(os.path.join(ROOT, "common", "kalola_common")):
    ROOT = os.path.dirname(ROOT)
for p in (SERVICE_DIR, os.path.join(ROOT, "common")):
    if p not in sys.path:
        sys.path.insert(0, p)
