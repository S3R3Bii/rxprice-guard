"""Offline markup and style checks. Browser and assistive technology checks are separate."""
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest


class Document(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.ids = {}
        self.duplicates = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if "id" in attrs:
            if attrs["id"] in self.ids:
                self.duplicates.append(attrs["id"])
            self.ids[attrs["id"]] = (tag, attrs)

    def elements(self, *names):
        return [attrs for tag, attrs in self.tags if tag in names]


def luminance(color):
    def linear(channel):
        v = int(channel, 16) / 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    color = {"white": "#ffffff"}.get(color, color)
    red, green, blue = (linear(color[i:i + 2]) for i in (1, 3, 5))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(a, b):
    low, high = sorted([luminance(a), luminance(b)])
    return (high + 0.05) / (low + 0.05)


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = Path(__file__).with_name("index.html").read_text(encoding="utf-8")
        cls.doc = Document()
        cls.doc.feed(cls.html)
        cls.doc.close()

    def test_accessible_structure_and_targets(self):
        doc = self.doc
        self.assertEqual(doc.elements("html")[0]["lang"], "en")
        self.assertEqual(len(doc.elements("h1")), 1)
        self.assertEqual(len(doc.elements("main")), 1)
        self.assertEqual(doc.duplicates, [])
        for target in doc.elements("form", "section"):
            self.assertEqual(doc.ids[target["aria-labelledby"]][0], "h2")
        for _, attrs in doc.tags:
            for attr in ("aria-controls", "aria-describedby", "aria-labelledby", "for"):
                for ref in attrs.get(attr, "").split():
                    self.assertIn(ref, doc.ids)

    def test_native_controls_and_sample_defaults(self):
        doc = self.doc
        controls = doc.elements("input", "select")
        names = [control["id"] for control in controls]
        self.assertCountEqual(names, ["ndc", "effective", "knowledge", "unit", "compare-date"])
        self.assertCountEqual(names, [label["for"] for label in doc.elements("label")])
        self.assertTrue(all("required" in control for control in controls))
        self.assertTrue(all("aria-describedby" in control for control in doc.elements("input")))
        self.assertEqual(doc.ids["ndc"][1]["pattern"], "[0-9]{11}")
        self.assertNotEqual(doc.ids["ndc"][1].get("type"), "number")
        self.assertEqual([c["value"] for c in doc.elements("input")],
                         ["00000000001", "2026-01-07", "2026-12-30", "2026-01-08"])
        self.assertEqual([opt["value"] for opt in doc.elements("option")], ["EA", "ML", "GM"])
        self.assertEqual([b["type"] for b in doc.elements("button")], ["submit", "submit"])
        self.assertFalse(any("tabindex" in attrs for _, attrs in doc.tags))

    def test_status_and_result_regions(self):
        doc = self.doc
        for status, output, button in [("status", "result", "check-button"),
                                       ("compare-status", "compare-output", "compare-button")]:
            attrs = doc.ids[status][1]
            self.assertEqual(attrs["role"], "status")
            self.assertEqual(attrs["aria-live"], "polite")
            self.assertEqual(attrs["aria-atomic"], "true")
            self.assertEqual(doc.ids[button][1]["aria-controls"], output)
            self.assertEqual(doc.ids[output][1]["aria-busy"], "false")

    def test_palette_and_keyboard_focus(self):
        # Check selected declared pairs. No browser cascade or pixel measurements.
        style = self.html.split("<style>")[1].split("</style>")[0]
        rules = dict(re.findall(r"([^{}]+)\{([^{}]+)\}", style))
        rules = {key.strip(): body for key, body in rules.items()}

        def color(selector, prop):
            return re.search(r"(?:^|;)\s*" + prop + r":([^;\s]+)", rules[selector])[1]

        for selector in ("body", "header", "input,select,button", "button", "[role=status]"):
            self.assertGreaterEqual(contrast(color(selector, "color"), color(selector, "background")), 4.5)
        self.assertGreaterEqual(contrast(color(".hint,dt,footer", "color"), color("body", "background")), 4.5)
        self.assertGreaterEqual(contrast(color("header p", "color"), color("header", "background")), 4.5)
        for selector, prop in [(":focus-visible", "outline"), ("input,select,button", "border")]:
            line = re.search(prop + r":(\d+)px solid (#[0-9a-f]{6})", rules[selector])
            self.assertGreaterEqual(int(line[1]), 3 if selector == ":focus-visible" else 1)
            self.assertGreaterEqual(contrast(line[2], "white"), 3)
        self.assertIn("min-height:44px", rules["input,select,button"])
        self.assertIn("grid-template-columns:minmax(0,1fr)", style.split("@media")[1])
        self.assertNotIn("user-scalable=no", self.html)

    def test_no_external_resources_or_html_interpolation(self):
        self.assertFalse(any("src" in attrs or "href" in attrs for _, attrs in self.doc.tags))
        self.assertEqual(len(self.doc.elements("script")), 1)
        self.assertNotIn("innerHTML", self.html)
        self.assertNotIn("insertAdjacentHTML", self.html)
        self.assertIn("fetch('/lookup'", self.html)
