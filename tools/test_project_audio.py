"""Run with python -B -m unittest tools.test_project_audio. No GPU or real projects."""
import io
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np
from fastapi.testclient import TestClient

from app import project_audio as audio
from app import server
from app.project import ProjectStore
from app.workflow_final import build_timeline_final
from app.workflow import build_timeline


def wav():
    data = io.BytesIO()
    with wave.open(data, "wb") as f:
        f.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        f.writeframes(np.repeat(np.arange(1, 25, dtype="<i2") * 700, 1000).tobytes())
    return data.getvalue()


def movie(path, count):
    with av.open(str(path), "w") as f:
        video = f.add_stream("libx264", rate=24)
        video.width, video.height = 64, 48
        for i in range(count):
            frame = av.VideoFrame.from_ndarray(np.full((48, 64, 3), 2*i % 255, "uint8"), format="rgb24")
            for p in video.encode(frame):
                f.mux(p)
        for p in video.encode():
            f.mux(p)


class AudioTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        cfg = server.load_config()
        cfg.update(output_dir=str(self.root), comfyui_input_dir=str(self.root / "input"))
        with patch.object(server, "ROOT", tmp.name), patch.object(server, "load_config", return_value=cfg):
            self.client = TestClient(server.create_app(), base_url="http://127.0.0.1:8787",
                                     client=("127.0.0.1", 10000))
        self.addCleanup(self.client.close)
        self.store = ProjectStore(str(self.root / "projects"))
        self.board = {"format":"h3_markdown","groups":[
            {"id":f"组{i:02d}", "frame_count":22,"seconds":22/24,
             "prompt":"subject_definitions\n<Subject 1>\nsummary\n[reference generation]\nretention_analysis\nx\ndetailed_description\ny",
             "images":[]} for i in (1, 2)]}
        script = self.root / "test.md"
        script.write_text("|组|成片帧区间|\n|01|[0, 10)|\n|02|[10, 21)|\n",encoding="utf-8")
        self.pid = self.store.create(str(script), lambda _: self.board)["id"]
        self.folder = self.root / "projects" / self.pid
        self.url = "/api/projects/" + self.pid + "/audio"

    def upload(self, data=None, name="test.wav"):
        return self.client.post(self.url, content=data if data is not None else wav(),
                                headers={"X-Filename":name})

    def test_import_and_permissions(self):
        self.assertEqual(self.client.get(self.url).status_code,404)
        r = self.upload()
        self.assertEqual(r.status_code,200,r.text[:150])
        self.assertEqual(r.json()["audio"]["samples"],48000)
        self.assertEqual(self.client.get(self.url,headers={"Range":"bytes=0-9"}).status_code,206)
        self.assertEqual(self.client.get(self.url,headers={"X-Director-Mode":"new"}).status_code,404)
        self.assertEqual(self.upload(b"bad", "bad.mp3").status_code,422)
        self.assertEqual(self.upload(b"", "empty.wav").status_code,422)
        self.assertEqual(self.upload(name="not.exe").status_code,422)
        self.assertEqual(self.client.post(self.url,headers={"Origin":"http://example.com"}).status_code,403)
        with patch.object(audio,"MAX_BYTES",5):
            self.assertEqual(self.upload().status_code,413)
        self.assertEqual(self.client.get(self.url[:-6]).json()["audio"]["name"],"test.wav")
        self.assertEqual(self.client.patch(self.url+"?mode=export").json()["audio"]["mode"],"export")
        self.store.update_state(self.pid, lambda s:s.update(run_checkpoint={"blocks":["组01"]}))
        self.assertEqual(self.client.delete(self.url).status_code,409)
        self.assertEqual(self.upload().status_code,409)
        self.store.update_state(self.pid,lambda s:s.pop("run_checkpoint"))
        self.assertIsNone(self.client.delete(self.url).json()["audio"])
        self.assertEqual(self.client.get(self.url).status_code,404)

    def test_slice_and_padding(self):
        track=self.upload().json()["audio"]
        t,_=build_timeline_final(self.board["groups"][1],{},{},"r2v")
        audio.attach(t,None,self.folder,"组02",self.root)
        self.assertEqual(t["segments"][0]["refAudios"],[])
        audio.attach(t,track,self.folder,"组02",self.root)
        self.assertEqual(t["output"]["audioMode"],"source")
        seg=t["segments"][0]
        self.assertIn("<Audio 1>",seg["prompt"])
        with wave.open(str(self.root / seg["refAudios"][0]["audioFile"])) as f:
            self.assertEqual(f.getnframes(),44000)
            x=np.frombuffer(f.readframes(44000),"<i2")[::2]
        # FFmpeg's mono-to-stereo matrix scales each channel by sqrt(1/2).
        self.assertAlmostEqual(float(x[500]),7700 / np.sqrt(2),delta=2)
        self.assertAlmostEqual(float(x[21500]),14700 / np.sqrt(2),delta=2)
        self.assertFalse(x[22000:].any())
        track["mode"]="reference"
        audio.attach(t,track,self.folder,"组02",self.root)
        self.assertEqual(t["output"]["audioMode"],"generate")
        self.assertEqual(seg["prompt"].count("<Audio 1>"),2)
        with self.assertRaises(ValueError):
            audio.plan(self.folder,{**self.board,"groups":self.board["groups"][:1]},track)

    def test_flac_and_export_only(self):
        data = io.BytesIO()
        with av.open(data, "w", format="flac") as output:
            a = output.add_stream("flac", rate=48000)
            a.layout = "stereo"
            frame = av.AudioFrame.from_ndarray(np.zeros((2, 24000), dtype=np.int16),
                                                format="s16p", layout="stereo")
            frame.sample_rate = 48000
            for packet in list(a.encode(frame)) + list(a.encode()):
                output.mux(packet)
        response = self.upload(data.getvalue(), "test.flac")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["audio"]["samples"], 24000)
        track = self.client.patch(self.url+"?mode=export").json()["audio"]
        t, _ = build_timeline_final(self.board["groups"][0], {}, {}, "r2v")
        audio.attach(t, track, self.folder, "组01", self.root)
        self.assertFalse(t["segments"][0]["refAudios"])
        self.assertEqual(t["output"]["audioMode"], "generate")

    def test_legacy_multiple_segments(self):
        track=self.upload().json()["audio"]
        b={"id":"b1","shots":[{"seconds":0.2,"text":"a"},{"seconds":0.2,"text":"b"}]}
        plan=audio.plan(self.folder,{"blocks":[b]},track)
        t,_=build_timeline(b,{},{},"r2v")
        audio.attach(t,plan,self.folder,"b1",self.root)
        self.assertEqual(len(t["segments"]),2)
        self.assertNotEqual(*[s["refAudios"] for s in t["segments"]])

    def test_export_selected_only(self):
        self.upload()
        movie(self.root/"clip.mp4",22)
        self.store.update_state(self.pid,lambda s:s.update(blocks={
            "组02":{"status":"done","final":{"filename":"clip.mp4"}}}))
        response=self.client.post(self.url[:-6]+"/stitch",json={"blocks":["组02"]})
        self.assertEqual(response.status_code,200,response.text)
        with av.open(response.json()["path"]) as f:
            self.assertEqual(f.streams.video[0].frames,11)
            self.assertEqual(f.streams.audio[0].rate,48000)
            signal=np.concatenate([s.to_ndarray()[0] for s in f.decode(audio=0)])
            self.assertGreater(float(signal[500:1400].mean()),0.12)


if __name__ == "__main__":
    unittest.main()
