"""只在由b2d-show.sh run创建的子进程启用；不修改系统site-packages。"""
import os
if os.environ.get('E2E_SHOW_RUN_DIR'):
    try:
        from b2d_show.integration import install
        install()
    except Exception as exc:
        import sys
        print('[E2E-AD-show] bootstrap failed: ' + repr(exc), file=sys.stderr, flush=True)
