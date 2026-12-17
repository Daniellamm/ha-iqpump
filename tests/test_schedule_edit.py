"""Weekly schedule edits using synthetic rows and the offline package only."""

from importlib import import_module
import sys
import unittest
from unittest.mock import patch

from _offline import component

schedule = component.schedule
if not hasattr(component, "schedule_edit"):
    # The offline loader removes the package after loading the HA platforms.
    with patch.dict(sys.modules, {
        component.__name__: component,
        f"{component.__name__}.schedule": schedule,
    }):
        import_module(f"{component.__name__}.schedule_edit")
editor = component.schedule_edit


def row(**overrides):
    return {
        "name": "Morning", "enabled": True, "days": ["Sun"],
        "start": "08:00", "stop": "10:00", "rpm": 950,
        **overrides,
    }


def encode(rows, original=()):
    return editor.encode_schedule(rows, min_rpm=600, max_rpm=3450, original=original)


class ScheduleEditTests(unittest.TestCase):
    def test_order_weekday_flags_and_exact_format_without_changing_input(self):
        first = row(days=["Sat", "Sun", "Tue"], name="Morning swim")
        second = row(enabled=False, days=["Mon"], rpm=1700, name="Été")
        encoded = encode([first, second])
        self.assertEqual(encoded, "Y080010000950YNYNNNYMorning swim|N080010001700NYNNNNNÉté")
        self.assertEqual(first["days"], ["Sat", "Sun", "Tue"])
        self.assertFalse(schedule.parse_schedule(encoded)[1].enabled)

    def test_last_enabled_program_can_be_disabled_but_list_cannot_be_cleared(self):
        original = schedule.parse_schedule(encode([row()]))
        self.assertEqual(encode([row(enabled=False)], original), "N080010000950YNNNNNNMorning")
        with self.assertRaises(ValueError):
            encode([], original)
        ten = [row(name=f"Slot {i}", enabled=False) for i in range(10)]
        self.assertEqual(len(schedule.parse_schedule(encode(ten))), 10)
        with self.assertRaises(ValueError):
            encode(ten + [row()])

    def test_incomplete_unknown_or_ill_typed_input_is_rejected(self):
        for invalid in (None, {}, (), [None], [()], [{}], [row(slot=1)], [row(in_window=True)]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                encode(invalid)
        for key in row():
            entry = row()
            del entry[key]
            with self.subTest(missing=key), self.assertRaises(ValueError):
                encode([entry])
        for field, values in (
            ("enabled", [None, "Y", 0, 1, []]),
            ("name", [None, 1, "", "   ", "x" * 129]),
            ("days", [None, [], "Sun", ("Sun",), ["Sunday"], ["Mon", "Mon"], [[]]]),
            ("start", ["1:00", "01:1", "24:00", "09:60", "10:00", " 01:00", "０１:00"]),
            ("stop", [None, 1200, "10:00:00", "08:00", "10:50Z", "10:00\n"]),
            ("rpm", [True, None, 950.0, "950", -1, 0, 550, 625, 3500, 10000]),
        ):
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    encode([row(**{field: value})])

    def test_errors_do_not_echo_names_or_other_untrusted_input(self):
        for invalid in ("|", "&", "=", "%", "+", "?", "#", ";", "<", ">", "\\", "\n",
                        "\t", "\0", "\x7f", "\u202e"):
            with self.subTest(character=invalid), self.assertRaises(ValueError) as error:
                encode([row(name=f"private{invalid}marker")])
            self.assertNotIn("private", str(error.exception))
        with self.assertRaises(ValueError) as error:
            encode([row(days=["private"])])
        self.assertNotIn("private", str(error.exception))

    def test_validation_uses_device_limits_and_never_rounds_an_edit(self):
        for speed in (800, 1800):
            encoded = editor.encode_schedule([row(rpm=speed)], min_rpm=800, max_rpm=1800)
            self.assertEqual(schedule.parse_schedule(encoded)[0].rpm, speed)
        for speed in (750, 875, 1850):
            with self.subTest(speed=speed), self.assertRaises(ValueError):
                editor.encode_schedule([row(rpm=speed)], min_rpm=800, max_rpm=1800)
        for limits in ((900, 800), (False, 1000), (600, "900"), (600.0, 1100),
                       (0, 1100), (600, 10000), (3600, 3700)):
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                editor.encode_schedule([row()], min_rpm=limits[0], max_rpm=limits[1])

    def test_original_speed_and_trailing_spaces_survive_a_time_change_or_deletion(self):
        first = "Y080010000950YNNNNNNMorning"
        second = "Y080010001225NYNNNNNSecond  "
        original = schedule.parse_schedule(first + "|" + second)
        second_row = row(days=["Mon"], rpm=1225, name="Second  ")
        self.assertEqual(encode([second_row], original), second)
        self.assertEqual(encode([row(), {**second_row, "start": "08:30"}], original),
                         first + "|" + second.replace("0800", "0830"))
        with self.assertRaises(ValueError):
            encode([row(), {**second_row, "rpm": 1275}], original)
        with self.assertRaises(ValueError):
            encode([row(rpm=1225), second_row], original)
        with self.assertRaises(ValueError):
            encode([second_row, {**second_row, "days": ["Tue"]}], original)
        with self.assertRaises(ValueError):
            editor.encode_schedule([second_row], min_rpm=600, max_rpm=1200, original=original)

    def test_only_preserves_an_exact_existing_disabled_placeholder(self):
        wire = "N000000000000NNNNNNN"
        original = schedule.parse_schedule(wire)
        placeholder = row(enabled=False, days=[], name="", start="00:00", stop="00:00", rpm=0)
        self.assertEqual(encode([placeholder], original), wire)
        with self.assertRaises(ValueError):
            encode([placeholder])
        with self.assertRaises(ValueError):
            encode([{**placeholder, "enabled": True}], original)

    def test_overlap_rejected_in_either_order_including_overnight_and_week_wrap(self):
        for first, second in (
            (row(), row()),
            (row(), row(start="09:10", stop="09:20")),
            (row(), row(start="09:59", stop="11:00")),
            (row(days=["Mon", "Tue"], start="23:30", stop="08:01"), row(days=["Wed"])),
            (row(days=["Sat"], start="22:00", stop="08:01"), row()),
            (row(days=["Sat"], start="23:59", stop="00:01"), row(start="00:00")),
        ):
            for pair in ([first, second], [second, first]):
                with self.subTest(rows=pair), self.assertRaisesRegex(ValueError, "overlap"):
                    encode(pair)

    def test_adjacent_or_disabled_windows_are_valid(self):
        rows = [
            row(), row(start="10:00", stop="11:00"), row(enabled=False),
            row(days=["Sat"], start="23:15", stop="08:00"), row(days=["Fri"]),
        ]
        self.assertEqual(len(schedule.parse_schedule(encode(rows))), 5)
        encode([row(days=["Sat"], start="23:59", stop="00:00"), row(start="00:00")])

    def test_roundtrip_disagreement_rejects_the_replacement(self):
        with patch.object(editor, "parse_schedule", return_value=()):
            with self.assertRaisesRegex(ValueError, "verified"):
                encode([row()])
