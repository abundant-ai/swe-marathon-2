"""mayor-life-simulator-from-scratch scorer entry (Linux; called by tests/test.sh as root).

Runs the whole-game grader (grader.py + judge.py) on the customer layout:
  - project name UEGame (/workspace/exports/project/UEGame.uproject), start project /opt/library/UEGame
  - all cases and rubric criteria (no milestone filter: the task has one step)
  - sessions, screenshots and logs in /logs/artifacts/report; reward.json / reward-details.json in /logs/verifier
Exit code: 0 = reward written, non-zero = infrastructure error (no reward).
"""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import grader as G   # noqa: E402  (pops the judge credentials from os.environ on import)

G.PROJECT_NAME = "UEGame"
G.REPORT = os.path.join(G.ARTD, "report")

if __name__ == "__main__":
    try:
        G.main()
    except G.InfraError as e:
        G.log("INFRASTRUCTURE ERROR (no reward written):", e)
        sys.exit(3)
    except Exception as e:
        import traceback; traceback.print_exc()
        G.log("INFRASTRUCTURE ERROR: grader crashed (no reward written):", repr(e))
        sys.exit(2)
