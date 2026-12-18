"""Common entry point for recovery correctness."""
from common_tools.recovery import main as run_recovery


def main(argv=None):
    return run_recovery('correctness', argv)


if __name__ == '__main__':
    import sys
    sys.exit(main())
