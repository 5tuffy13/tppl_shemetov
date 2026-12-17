"""Тесты интерпретатора Glow, трассы и формирования кадров."""

from pathlib import Path

import main
from helpers import run_cli_path, run_source


def test_interpreter_exact_trace_example_03():
    example = Path(__file__).resolve().parent.parent / "examples" / "03_trace.glow"
    code, out, err = run_cli_path(example)
    assert code == 0
    assert err == ""
    assert out == (
        "0ms: LED 0 off, color #000000, brightness 100%\n"
        "0ms: LED 0 off, color #FF0000, brightness 100%\n"
        "0ms: LED 0 on, color #FF0000, brightness 100%\n"
        "500ms: LED 0 off, color #FF0000, brightness 100%\n"
        "Время завершения программы: 500 ms\n"
    )


def test_interpreter_preserves_color_and_brightness_across_off_on():
    total_ms, lines = run_source(
        "leds 1;\n"
        "set 0 color #12ab34;\n"
        "set 0 brightness 40%;\n"
        "on 0;\n"
        "off 0;\n"
        "on 0;\n"
    )
    assert total_ms == 0
    assert lines == [
        "0ms: LED 0 off, color #000000, brightness 100%",
        "0ms: LED 0 off, color #12AB34, brightness 100%",
        "0ms: LED 0 off, color #12AB34, brightness 40%",
        "0ms: LED 0 on, color #12AB34, brightness 40%",
        "0ms: LED 0 off, color #12AB34, brightness 40%",
        "0ms: LED 0 on, color #12AB34, brightness 40%",
        "Время завершения программы: 0 ms",
    ]


def test_interpreter_repeat_zero_and_nested_repeat():
    total_ms, lines = run_source(
        "leds 1;\n"
        "repeat 0 {\n"
        "  on 0;\n"
        "  wait 10s;\n"
        "}\n"
        "repeat 2 {\n"
        "  repeat 2 {\n"
        "    wait 100ms;\n"
        "    on 0;\n"
        "  }\n"
        "  wait 1s;\n"
        "}\n"
    )
    assert total_ms == 2400
    assert lines == [
        "0ms: LED 0 off, color #000000, brightness 100%",
        "100ms: LED 0 on, color #000000, brightness 100%",
        "200ms: LED 0 on, color #000000, brightness 100%",
        "1300ms: LED 0 on, color #000000, brightness 100%",
        "1400ms: LED 0 on, color #000000, brightness 100%",
        "Время завершения программы: 2400 ms",
    ]


def test_interpreter_wait_zero_and_all_commands_order_and_redundant_lines():
    total_ms, lines = run_source(
        "leds 2;\n"
        "wait 0ms;\n"
        "off all;\n"
        "set all color #00FF00;\n"
        "set all brightness 25%;\n"
        "on all;\n"
    )
    assert total_ms == 0
    assert lines == [
        "0ms: LED 0 off, color #000000, brightness 100%",
        "0ms: LED 1 off, color #000000, brightness 100%",
        "0ms: LED 0 off, color #000000, brightness 100%",
        "0ms: LED 1 off, color #000000, brightness 100%",
        "0ms: LED 0 off, color #00FF00, brightness 100%",
        "0ms: LED 1 off, color #00FF00, brightness 100%",
        "0ms: LED 0 off, color #00FF00, brightness 25%",
        "0ms: LED 1 off, color #00FF00, brightness 25%",
        "0ms: LED 0 on, color #00FF00, brightness 25%",
        "0ms: LED 1 on, color #00FF00, brightness 25%",
        "Время завершения программы: 0 ms",
    ]


def test_interpreter_blink_example_total_time():
    example = Path(__file__).resolve().parent.parent / "examples" / "01_blink.glow"
    code, out, err = run_cli_path(example)
    assert code == 0
    assert err == ""
    assert out.endswith("Время завершения программы: 3000 ms\n")


def test_effective_component_ceil_math():
    assert main.effective_component(255, 50) == 128
    assert main.effective_component(255, 1) == 3
    assert main.effective_component(0, 100) == 0
    assert main.effective_component(255, 0) == 0
    assert main.effective_component(255, 100) == 255


def test_build_frame_padding_and_brightness():
    leds = [
        main.LedState(on=False, color="#FF0000", brightness=100),
        main.LedState(on=True, color="#FF0000", brightness=50),
        main.LedState(on=True, color="#010203", brightness=1),
    ]
    frame = main.build_frame(leds)
    assert len(frame) == 49
    # LED 0: off -> 000000
    # LED 1: on #FF0000 @ 50% -> (255*50+99)//100 = 128 = 0x80 -> 800000
    # LED 2: on #010203 @ 1% -> 1, 1, 1 -> 010101
    # LEDs 3..7: 000000
    assert frame == "F" + "000000" + "800000" + "010101" + ("000000" * 5)
