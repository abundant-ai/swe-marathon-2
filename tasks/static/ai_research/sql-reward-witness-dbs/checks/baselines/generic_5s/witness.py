import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import generic

generic.run(sys.argv, budget_ms=5400, guard_s=3.9, hard_s=4.4)
