# -*- coding: utf-8 -*-
"""
运行全部自检： python tests/run_all.py
任一失败则退出码非 0。
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = ["selftest_sharedcopy.py", "selftest_merge.py",
         "selftest_get_session.py", "selftest_main.py"]


def main():
    failed = []
    for name in TESTS:
        print("\n" + "=" * 60)
        print(">>> %s" % name)
        print("=" * 60)
        p = subprocess.run([sys.executable, "-X", "utf8", os.path.join(HERE, name)],
                           cwd=os.path.dirname(HERE))
        if p.returncode != 0:
            failed.append(name)
    print("\n" + "=" * 60)
    if failed:
        print("失败：%s" % failed)
        return 1
    print("全部自检通过（%d 个脚本）" % len(TESTS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
