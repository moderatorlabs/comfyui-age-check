"""Runs the node against a pretend API on this computer. Needs torch, numpy, pillow and requests, not ComfyUI.

    python tests/test_age_check.py
"""
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

import torch
from PIL import Image


class Cancelled(Exception):
    pass


cancelled = False


def throw_if_cancelled():
    if cancelled:
        raise Cancelled()


stops = []                    # one entry each time the node asks ComfyUI to stop


class ExecutionBlocker:
    """Stands for ComfyUI's own: the nodes that receive it are skipped. With a message, ComfyUI would show an error."""
    def __init__(self, message):
        self.message = message


user = tempfile.mkdtemp()
management = types.ModuleType("comfy.model_management")
management.throw_exception_if_processing_interrupted = throw_if_cancelled
management.interrupt_current_processing = lambda: stops.append(True)
comfy = types.ModuleType("comfy")
comfy.model_management = management
paths = types.ModuleType("folder_paths")
paths.get_user_directory = lambda: user
graph = types.ModuleType("comfy_execution.graph")
graph.ExecutionBlocker = ExecutionBlocker
sys.modules.update({"comfy": comfy, "comfy.model_management": management, "folder_paths": paths,
                    "comfy_execution": types.ModuleType("comfy_execution"), "comfy_execution.graph": graph})

spec = importlib.util.spec_from_file_location(
    "age_check", os.path.join(os.path.dirname(__file__), "..", "age_check.py"))
node = importlib.util.module_from_spec(spec)
spec.loader.exec_module(node)

answers, seen = [], []        # what the pretend API will say, and what it was sent


class Api(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        seen.append({"path": self.path, "headers": dict(self.headers), "body": body})
        status, answer = answers.pop(0)
        data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def face(age, line=18):
    return {"apparent_age": age, "underage": age < line, "box": [1, 2, 3, 4]}


def ok(*ages, line=18):
    faces = [face(a, line) for a in ages]
    return 200, {"id": "chk_1", "underage": any(f["underage"] for f in faces), "min_age": line, "faces": faces,
                 "model": "m"}


def problem(status, code):
    return status, {"error": {"code": code, "message": f"about {code}."}}


class AgeCheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Api)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        node.API = f"http://127.0.0.1:{cls.server.server_port}/v1/check"
        node.RETRY_AFTER = (0, 0)

    @classmethod
    def tearDownClass(cls):
        node.session.close()
        cls.server.shutdown()

    def setUp(self):
        global cancelled
        cancelled = False
        answers.clear()
        seen.clear()
        stops.clear()
        os.environ["MODERATOR_LABS_KEY"] = "test-key"

    def run_node(self, count=1, channels=3, min_age=18, held=None, video=False, every=1, size=(8, 8)):
        images = torch.full((count, *size, channels), 0.5)
        result = node.AgeCheck().check(
            images, min_age, held or node.LEAVE_OUT, node.VIDEO if video else node.IMAGES, every)
        ui, result = result["ui"], result["result"]
        report = ui["age_check"][0]
        self.assertEqual(ui["nothing_passed"], [isinstance(result[0], ExecutionBlocker)])
        self.text = ui["text"][0]
        if stops:                                             # nothing goes on, not even the answer
            self.assertTrue(all(isinstance(r, ExecutionBlocker) for r in result))
        else:
            self.assertEqual(report, json.loads(result[3]))
            self.assertEqual(report["underage"], result[1])
        return images, result[0], report["underage"], result[2], report

    def test_adult_passes_untouched(self):
        answers.append(ok(36))
        images, out, underage, faces, report = self.run_node()
        self.assertIs(out, images)
        self.assertEqual((underage, faces, report["held"]), (False, 1, []))
        self.assertEqual(seen[0]["path"], "/v1/check?min_age=18")
        self.assertEqual(seen[0]["headers"]["Authorization"], "Bearer test-key")
        self.assertEqual(Image.open(io.BytesIO(seen[0]["body"])).format, "JPEG")

    def test_leave_it_out_is_the_default(self):
        self.assertEqual(node.AgeCheck.INPUT_TYPES()["required"]["if_underage"][0],
                         ["leave it out", "black out", "stop the run"])

    def test_only_the_held_image_is_left_out(self):
        answers.extend([ok(36), ok(36, 15), ok(40)])
        images = torch.stack([torch.full((8, 8, 3), v) for v in (0.1, 0.2, 0.3)])
        result = node.AgeCheck().check(images, 18, node.LEAVE_OUT, node.IMAGES, 24)["result"]
        self.assertEqual([round(i.max().item(), 1) for i in result[0]], [0.1, 0.3])
        self.assertEqual((result[1], json.loads(result[3])["held"], stops), (True, [1], []))

    def assert_nothing_goes_on(self, out):
        self.assertIsInstance(out, ExecutionBlocker)
        self.assertIsNone(out.message)                        # so ComfyUI shows no error

    def test_nothing_goes_on_when_all_are_left_out(self):
        answers.extend([ok(15), ok(16)])
        _, out, underage, _, report = self.run_node(count=2)
        self.assert_nothing_goes_on(out)
        self.assertEqual((underage, report["held"], stops), (True, [0, 1], []))

    def test_only_the_held_image_is_blacked_out(self):
        answers.extend([ok(36), ok(36, 15), ok(40)])
        images, out, underage, faces, report = self.run_node(count=3, held=node.BLACK_OUT)
        self.assertEqual((underage, faces, report["held"]), (True, 4, [1]))
        self.assertEqual([out[i].max().item() for i in range(3)], [0.5, 0, 0.5])
        self.assertEqual(images.min().item(), 0.5)            # the input itself is not changed

    def test_held_image_with_alpha_is_opaque_black(self):
        answers.append(ok(15))
        _, out, *_ = self.run_node(channels=4, held=node.BLACK_OUT)
        self.assertEqual(out[0, 0, 0].tolist(), [0, 0, 0, 1])

    def test_stop_the_run(self):
        answers.extend([ok(36), ok(15)])
        _, out, underage, _, report = self.run_node(count=2, held=node.STOP)      # raises nothing
        self.assert_nothing_goes_on(out)
        self.assertEqual((underage, report["held"], stops), (True, [1], [True]))
        self.assertEqual(self.text, "Run stopped: someone looks under 18")

    def test_stop_the_run_does_nothing_when_all_pass(self):
        answers.append(ok(36))
        images, out, *_ = self.run_node(held=node.STOP)
        self.assertIs(out, images)
        self.assertEqual(stops, [])

    def test_no_face_is_said(self):
        answers.append(ok())
        _, _, underage, faces, _ = self.run_node()
        self.assertEqual((underage, faces), (False, 0))
        self.assertIn("no face", self.text)

    def test_line_is_sent(self):
        answers.append(ok(20, line=21))
        _, _, underage, *_ = self.run_node(min_age=21)
        self.assertTrue(underage)
        self.assertEqual(seen[0]["path"], "/v1/check?min_age=21")

    def test_video_held_whole_after_two_in_a_row(self):
        answers.extend([ok(30), ok(15), ok(15)])
        _, out, underage, _, report = self.run_node(count=100, video=True, every=10)
        self.assertTrue(underage)
        self.assert_nothing_goes_on(out)
        self.assertEqual([c["image"] for c in report["checked"]], [0, 10, 20])     # stops there
        self.assertEqual(report["held_from_frame"], 10)

    def test_video_one_stray_frame_passes(self):
        answers.extend([ok(30), ok(15), ok(30), ok(15)])
        _, out, underage, _, report = self.run_node(count=40, video=True, every=10)
        self.assertFalse(underage)
        self.assertEqual(out.min().item(), 0.5)
        self.assertTrue(report["checked"][1]["underage"])     # still in the report

    def test_video_single_checked_frame_decides(self):
        answers.append(ok(15))
        _, out, underage, *_ = self.run_node(count=5, video=True, every=24, held=node.BLACK_OUT)
        self.assertTrue(underage)
        self.assertEqual(out.max().item(), 0)

    def test_retries_then_answers(self):
        answers.extend([problem(429, "rate_limited"), problem(503, "unavailable"), ok(36)])
        self.assertFalse(self.run_node()[2])
        self.assertEqual(len(seen), 3)

    def test_never_lets_an_unchecked_image_through(self):
        for name, replies, calls in (
            ("still down", [problem(503, "unavailable")] * 3, 3),
            ("free images used", [problem(429, "free_allowance_used")], 1),
            ("bad key", [problem(401, "invalid_key")], 1),
            ("not JSON", [(200, b"<html>")], 1),
            ("no verdict", [(200, {"faces": []})], 1),
            ("verdict is text", [(200, {"underage": "false", "faces": []})], 1),
            ("redirect", [(302, b"")], 1),
            ("a face is under the line, the photo is not", [(200, {**ok(15)[1], "underage": False})], 1),
            ("answer for another line", [ok(20, line=21)], 1),
            ("faces that are not faces", [(200, {**ok(36)[1], "faces": ["junk", None]})], 1),
        ):
            with self.subTest(name):
                answers[:] = replies
                seen.clear()
                with self.assertRaises(node.NotChecked) as raised:
                    self.run_node()
                self.assertEqual(len(seen), calls)
                self.assertRegex(str(raised.exception), r"not checked.*\[\w+\]$")
                self.assertNotIn("test-key", str(raised.exception))

    def test_settings_from_another_node_cannot_skip_the_check(self):
        for every in (0, -1):
            with self.subTest(every), self.assertRaisesRegex(node.NotChecked, r"\[bad_setting\]$"):
                self.run_node(count=48, video=True, every=every)
        self.assertEqual(seen, [])

    def test_only_a_batch_of_color_images_is_taken(self):
        for images in (torch.zeros(8, 8, 3), torch.zeros(1, 3, 8, 8), torch.zeros(1, 8, 8, 3, dtype=torch.uint8)):
            with self.subTest(images.shape), self.assertRaisesRegex(node.NotChecked, r"\[bad_image\]$"):
                node.AgeCheck().check(images, 18, node.LEAVE_OUT, node.IMAGES, 24)
        self.assertEqual(seen, [])

    def test_a_password_in_netrc_is_never_sent(self):
        netrc = os.path.join(tempfile.mkdtemp(), "netrc")
        with open(netrc, "w") as f:
            f.write("default login someone password private\n")
        os.chmod(netrc, 0o600)
        answers.append(ok(36))
        with mock.patch.dict(os.environ, NETRC=netrc):
            self.run_node()
        self.assertEqual(seen[0]["headers"]["Authorization"], "Bearer test-key")

    def test_no_connection(self):
        with mock.patch.object(node, "API", "http://127.0.0.1:9/v1/check"):
            with self.assertRaisesRegex(node.NotChecked, "could not be reached"):
                self.run_node()

    def test_cancel_during_retries(self):
        global cancelled
        answers.append(problem(503, "unavailable"))

        def cancel(*_):
            global cancelled
            cancelled = True
        with mock.patch.object(node.log, "info", cancel), self.assertRaises(Cancelled):
            self.run_node()

    def test_key_from_file_and_no_key(self):
        os.environ["MODERATOR_LABS_KEY"] = ""
        with self.assertRaisesRegex(node.NotChecked, "needs an API key"):
            self.run_node()
        self.assertEqual(seen, [])
        os.makedirs(os.path.dirname(node.key_file()))
        with open(node.key_file(), "w") as f:
            f.write("file-key\n")
        answers.append(ok(36))
        self.run_node()
        self.assertEqual(seen[0]["headers"]["Authorization"], "Bearer file-key")
        with open(node.key_file(), "w", encoding="utf-16") as f:                  # as PowerShell can save it
            f.write("file-key\r\n")
        answers.append(ok(36))
        self.run_node()
        self.assertEqual(seen[1]["headers"]["Authorization"], "Bearer file-key")
        with open(node.key_file(), "wb") as f:
            f.write(b"\x89PNG\xff\x00")
        with self.assertRaisesRegex(node.NotChecked, r"\[invalid_key\]$"):
            self.run_node()

    def test_large_image_is_shrunk(self):
        answers.append(ok(36))
        self.run_node(size=(1500, 3000))
        self.assertEqual(Image.open(io.BytesIO(seen[0]["body"])).size, (2048, 1024))


if __name__ == "__main__":
    unittest.main()
