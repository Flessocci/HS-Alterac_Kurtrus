"""鼠标回调参数解析测试（纯逻辑，不依赖 pynput / tkinter / 截屏）。

运行：
    cd 项目根目录
    python tests/test_input_events.py

背景（回归守护）
----------------
pynput 的 Listener 对回调是【按位置】传参的（见其
``pynput._util.AbstractListener._wrap``：``lambda *a: f(*a[:actual])``），
形参名不参与匹配。规范顺序为 ``on_click(x, y, button, pressed[, injected])``。

历史 bug：代码里写成 ``def on_click(x, y, pressed, button)``，结果
``button`` 实际拿到布尔值，``button == Button.right`` 恒为 False，
表现为"debug 里能看到右键按下/抬起、但永远不触发识别"。
本测试同时覆盖"规范顺序"与"写反顺序"两种调用，确保都不会再静默失效。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from hearth_height_overlay.capture import parse_click_args


class FakeButton:
    """模拟 pynput.mouse.Button：是普通对象、绝不是 bool。"""

    def __init__(self, name: str):
        self.name = name

    def __eq__(self, other):
        return isinstance(other, FakeButton) and other.name == self.name

    def __hash__(self):
        return hash(self.name)

    def __repr__(self):
        return "FakeButton(%s)" % self.name


RIGHT = FakeButton("right")
LEFT = FakeButton("left")


def test_normal_order():
    """规范顺序 (x, y, button, pressed)：直接还原。"""
    x, y, button, pressed = parse_click_args(100, 200, RIGHT, True)
    assert (x, y) == (100, 200)
    assert button is RIGHT and button == RIGHT
    assert pressed is True
    print("规范顺序解析 [OK]")


def test_swapped_order():
    """顺序被写反 (x, y, pressed, button)：靠类型判别纠正，而不是静默失效。"""
    x, y, button, pressed = parse_click_args(100, 200, True, RIGHT)
    assert button is RIGHT and button == RIGHT, "写反顺序时未能还原出 button"
    assert pressed is True, "写反顺序时未能还原出 pressed"

    # 抬起事件同样要正确
    x, y, button, pressed = parse_click_args(100, 200, False, RIGHT)
    assert button is RIGHT and pressed is False
    print("写反顺序纠正 [OK]")


def test_with_injected_arg():
    """兼容 pynput 1.8 的第五个参数 injected（应被安全忽略）。"""
    x, y, button, pressed = parse_click_args(1, 2, RIGHT, True, False)
    assert button is RIGHT and pressed is True

    x, y, button, pressed = parse_click_args(1, 2, RIGHT, False, False)
    assert button is RIGHT and pressed is False

    # injected=True（系统注入事件）也不应影响解析
    x, y, button, pressed = parse_click_args(1, 2, RIGHT, True, True)
    assert button is RIGHT and pressed is True
    print("含 injected 参数解析 [OK]")


def test_trigger_condition():
    """复现触发判定：无论按哪种顺序书写，右键按下都必须判定为触发。"""
    target = RIGHT

    _, _, b, p = parse_click_args(0, 0, RIGHT, True)
    assert (p and b == target) is True, "规范顺序下右键按下未判定为触发"

    _, _, b, p = parse_click_args(0, 0, True, RIGHT)  # 历史 bug 的书写顺序
    assert (p and b == target) is True, "写反顺序下右键按下未判定为触发（回归）"

    # 左键按下不应触发
    _, _, b, p = parse_click_args(0, 0, LEFT, True)
    assert (p and b == target) is False, "左键按下不应触发识别"

    # 右键抬起不应触发
    _, _, b, p = parse_click_args(0, 0, RIGHT, False)
    assert (p and b == target) is False, "右键抬起不应触发识别"
    print("触发判定 [OK]")


def test_too_few_args():
    """参数不足应明确报错，而不是悄悄当成未触发。"""
    raised = False
    try:
        parse_click_args(0, 0, RIGHT)
    except ValueError:
        raised = True
    assert raised, "参数不足时未抛出 ValueError"
    print("参数不足保护 [OK]")


def test_main_imports_parse_helper():
    """回归本次事故：main.py 必须【真正导入】 parse_click_args。

    历史 bug：on_click 里调用了 parse_click_args，却忘了在文件顶部 import，
    运行到回调时抛 NameError: name 'parse_click_args' is not defined，
    且该异常冒泡到 pynput 监听线程，表现为"能看到右键按下、却不触发识别"。
    只检查字符串出现过是不够的（上次正是这么漏掉的），这里改用 AST 核验。
    """
    import ast

    path = os.path.join(ROOT, "src", "hearth_height_overlay", "main.py")
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src)

    imported: set = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                imported.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imported.add((alias.asname or alias.name).split(".")[0])

    assert "parse_click_args" in imported, \
        "main.py 使用了 parse_click_args 但没有 import（会在回调里抛 NameError）"

    # 同时保证没有把参数顺序再次写反
    assert "on_click(x, y, pressed, button)" not in src, \
        "main.py 中重新出现了参数顺序写反的 on_click 签名"
    print("main 正确导入 parse_click_args [OK]")


def test_main_has_no_undefined_module_level_calls():
    """静态防线：main.py 不得存在"未导入/未定义就使用"的名字（NameError）。

    这是针对"用了某函数却忘记 import"这类事故的通用兜底——在测试期就失败，
    而不必等到用户在游戏里点右键才暴露。静态分析直接用成熟工具 pyflakes；
    若当前环境没装 pyflakes（普通用户运行时不需要），则跳过本项，
    上面的 test_main_imports_parse_helper 始终提供针对本次事故的硬保证，
    CI 与打包前检查会安装 pyflakes，确保该防线在发布前一定执行。
    """
    try:
        from pyflakes.api import check
        from pyflakes.messages import UndefinedName
    except ImportError:
        print("main 无未定义名检查跳过（未安装 pyflakes，CI 会安装）[SKIP]")
        return

    class _Collector:
        def __init__(self):
            self.msgs = []

        def unexpectedError(self, *a):  # noqa: D401
            pass

        def syntaxError(self, *a):
            pass

        def flake(self, m):
            self.msgs.append(m)

    path = os.path.join(ROOT, "src", "hearth_height_overlay", "main.py")
    src = open(path, encoding="utf-8").read()
    collector = _Collector()
    check(src, path, collector)
    undefined = [
        "%s@L%d" % (m.message_args[0], m.lineno)
        for m in collector.msgs
        if isinstance(m, UndefinedName)
    ]
    assert not undefined, "main.py 存在未定义名（运行时会 NameError）：%s" % undefined
    print("main 无未定义名（pyflakes 静态防线）[OK]")


def main():
    test_normal_order()
    test_swapped_order()
    test_with_injected_arg()
    test_trigger_condition()
    test_too_few_args()
    test_main_imports_parse_helper()
    test_main_has_no_undefined_module_level_calls()
    print("\n鼠标回调参数测试全部通过 [OK]")


if __name__ == "__main__":
    main()
