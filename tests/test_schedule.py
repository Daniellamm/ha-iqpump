"""Synthetic i2d schedules. No controller, network, or host timezone is used."""

from datetime import UTC, datetime
import unittest

from _offline import component

schedule = component.schedule
SUNDAY = "Y080010000950YNNNNNNMorning"
ZONE = "America/New_York"


def evaluate(value, instant, zone=ZONE):
    return schedule.evaluate_schedule(
        schedule.parse_schedule(value), datetime.fromisoformat(instant), zone
    )


class ScheduleParsingTests(unittest.TestCase):
    def test_fixed_width_fields_sunday_first_and_optional_terminator(self):
        value = SUNDAY + "|N000000000000NNNNNNN|Y220023002000NYNNNNYEvening"
        result = evaluate(value + "|", "2025-01-05T13:00:00Z")
        self.assertEqual(result, evaluate(value, "2025-01-05T13:00:00Z"))
        self.assertEqual(result["programs"][0], {
            "slot": 1, "name": "Morning", "enabled": True, "days": ["Sun"],
            "start": "08:00", "stop": "10:00", "rpm": 950, "in_window": True,
        })
        self.assertEqual(result["programs"][1], {
            "slot": 2, "name": "", "enabled": False, "days": [],
            "start": "00:00", "stop": "00:00", "rpm": 0, "in_window": False,
        })
        self.assertEqual(result["programs"][2]["days"], ["Mon", "Sat"])
        self.assertEqual(result["next_slots"], [3])
        self.assertEqual(result["time_status"], "ok")

    def test_malformed_payload_never_publishes_partial_or_renumbered_slots(self):
        for bad in (
            None, False, 0, {}, [], "", "|", "|" + SUNDAY, SUNDAY + "||",
            SUNDAY + "||" + SUNDAY, "Y0800", "X" + SUNDAY[1:],
            SUNDAY.replace("0800", "2400"), SUNDAY.replace("1000", "1160"),
            SUNDAY.replace("0800", "1000"), SUNDAY.replace("0950", "0000"),
            SUNDAY.replace("0950", "０950"), SUNDAY.replace("YNN", "Y?N"),
            SUNDAY + "|invalid", SUNDAY + "\n", SUNDAY + "\x00",
            SUNDAY[:20] + "a" * 129, "|".join([SUNDAY] * 11),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                schedule.parse_schedule(bad)

    def test_names_can_be_empty_or_unicode_and_duplicate_slots_are_preserved(self):
        name = "Été ☀"
        records = [SUNDAY[:20], SUNDAY[:20] + name] + [SUNDAY[:20] + "x" * 128] * 8
        result = evaluate("|".join(records) + "|", "2025-01-05T12:00:00Z")
        self.assertEqual(result["programs"][0]["name"], "")
        self.assertEqual(result["programs"][1]["name"], name)
        self.assertEqual(result["next_slots"], list(range(1, 11)))


class ScheduleWindowTests(unittest.TestCase):
    def test_start_inclusive_stop_exclusive_and_next_is_strictly_future(self):
        before = evaluate(SUNDAY, "2025-01-05T12:59:59Z")
        self.assertEqual(before["in_window_slots"], [])
        self.assertEqual(before["next_start"].isoformat(), "2025-01-05T08:00:00-05:00")
        self.assertEqual(evaluate(SUNDAY, "2025-01-05T15:00:00Z")["in_window_slots"], [])
        self.assertEqual(evaluate(SUNDAY, "2025-01-05T08:00:00-05:00"), {
            "programs": [{
                "slot": 1, "name": "Morning", "enabled": True, "days": ["Sun"],
                "start": "08:00", "stop": "10:00", "rpm": 950, "in_window": True,
            }],
            "in_window_slots": [1], "next_slots": [1], "time_status": "ok",
            "next_start": datetime(2025, 1, 12, 13, tzinfo=UTC),
        })

    def test_overnight_saturday_start_overlap_and_tied_upcoming_windows(self):
        value = "|".join((
            "Y230002001200NNNNNNYOvernight", "Y000001301250YNNNNNNOverlap",
            "N010002001200YYYYYYYDisabled", SUNDAY, SUNDAY,
        ))
        result = evaluate(value, "2025-01-05T05:30:00Z")
        self.assertEqual(result["in_window_slots"], [1, 2])
        self.assertEqual(result["next_slots"], [4, 5])
        self.assertEqual(result["next_start"].hour, 8)
        self.assertEqual(evaluate(value, "2025-01-05T07:00:00Z")["in_window_slots"], [])

    def test_disabled_or_no_selected_days_have_no_start(self):
        value = "N080010001000YYYYYYYNever|Y080010001100NNNNNNNNo days"
        result = evaluate(value, "2025-01-05T13:00:00Z")
        self.assertIsNone(result["next_start"])
        self.assertEqual(result["next_slots"], [])
        self.assertEqual(result["in_window_slots"], [])

    def test_invalid_zone_retains_programs_without_local_clock_fallback(self):
        for zone in (None, "", [], 42, "Bogus/Zone", "localtime", "posixrules",
                     "/UTC", "../UTC", "UTC\x00", "right/UTC", "A" * 129):
            with self.subTest(zone=zone):
                result = evaluate(SUNDAY, "2025-01-05T13:00:00Z", zone)
                self.assertEqual(result["time_status"], "timezone_unknown")
                self.assertIsNone(result["in_window_slots"])
                self.assertIsNone(result["programs"][0]["in_window"])
                self.assertEqual(result["programs"][0]["start"], "08:00")
                self.assertIsNone(result["next_start"])
                self.assertEqual(result["next_slots"], [])
        with self.assertRaises(ValueError):
            evaluate(SUNDAY, "2025-01-05T08:00:00")

    def test_dst_gap_and_fold_are_not_shifted_or_assigned_an_arbitrary_offset(self):
        for day, hhmm, status in (
            ("2025-03-09", "0230", "nonexistent_time"),
            ("2025-11-02", "0130", "ambiguous_time"),
        ):
            with self.subTest(day=day):
                value = f"Y{hhmm}04001000YNNNNNNSunday"
                before = evaluate(value, day + "T05:00:00Z")
                self.assertEqual(before["time_status"], status)
                self.assertIsNone(before["next_start"])
                self.assertEqual(before["next_slots"], [])
                self.assertEqual(before["in_window_slots"], [])
                during = evaluate(value, day + "T07:45:00Z")
                self.assertIsNone(during["programs"][0]["in_window"])
                self.assertIsNone(during["in_window_slots"])
                self.assertEqual(during["time_status"], status)
                self.assertEqual(evaluate(value, day + "T10:00:00Z")["time_status"], "ok")

    def test_earlier_known_event_wins_over_later_clock_uncertainty(self):
        value = "Y003001001200YNNNNNNEarly|Y023004001100YNNNNNNGap"
        result = evaluate(value, "2025-03-09T05:00:00Z")
        self.assertEqual(result["next_slots"], [1])
        self.assertEqual(result["time_status"], "ok")

    def test_ambiguous_end_does_not_hide_a_known_next_start(self):
        value = "Y230001301100NNNNNNYOvernight|" + SUNDAY
        result = evaluate(value, "2025-11-02T06:00:00Z")
        self.assertIsNone(result["in_window_slots"])
        self.assertEqual(result["time_status"], "ambiguous_time")
        self.assertEqual(result["next_slots"], [2])
