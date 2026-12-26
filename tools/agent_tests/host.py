"""只供自动化测试。例外仅限本轮自制站点，正式入口和构建不带这个参数。"""
import sys
from pathlib import Path

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from link_agent.entry import dispatch
    from tools.agent_tests.fixture import sandbox_runtime
    from tools.agent_tests.mock_sites import install

    port, sandbox = sys.argv[1:3]
    base = Path(sandbox).resolve()
    runtime = sandbox_runtime(base, int(port))
    install(runtime.sample_origin)
    if sys.argv[3:] in (['drain'], ['app-drain'], ['app-resume']):
        from tools.agent_tests import faults
        faults.install(base)
    raise SystemExit(dispatch(runtime, sys.argv[3:]))
