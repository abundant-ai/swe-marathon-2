import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import generic

generic.run(sys.argv, budget_ms=2000, guard_s=1.5, hard_s=1.8)
