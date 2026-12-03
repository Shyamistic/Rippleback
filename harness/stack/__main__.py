import sys

from .cp3 import main as cp3_main
from .detect import main as detect_main
from .proof import main as proof_main

if len(sys.argv) > 1 and sys.argv[1] == "cp3":
    sys.exit(cp3_main(sys.argv[2:]))
if len(sys.argv) > 1 and sys.argv[1] == "detect":
    sys.exit(detect_main(sys.argv[2:]))
sys.exit(proof_main())
