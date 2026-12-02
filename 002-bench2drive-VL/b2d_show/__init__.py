'''Bench2Drive-VL模块入口；共享记录核心，保持配置、状态和页面独立。'''
import os
from pathlib import Path

MODULE_HOME = Path(__file__).resolve().parent.parent
os.environ['E2E_SHOW_HOME'] = str(MODULE_HOME)
__path__.append(str(MODULE_HOME.parent / '001-bench2drive' / 'b2d_show'))
