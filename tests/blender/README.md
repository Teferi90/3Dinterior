# Blender 테스트 (④ 실행 층)

```bash
# 실제 Blender 5.2 LTS
blender --background --factory-startup --python-exit-code 1 --python tests/blender/run_tests.py

# Blender를 설치할 수 없는 환경: PyPI bpy (Blender 5.2.x, Python 3.13 전용)
python3.13 -m venv ~/bpyenv && ~/bpyenv/bin/pip install "bpy>=5.2,<5.3" && ~/bpyenv/bin/pip install -e .
~/bpyenv/bin/python tests/blender/run_tests.py            # -- -k at9 처럼 일부만
```

- 테스트는 계획 층(`scene_builder/plan.py`)도 같은 프로세스에서 부르므로, Blender 내장 Python에도 의존 패키지가 필요합니다:
  `<blender>/5.2/python/bin/python3.13 -m pip install -e .` (shapely, numpy, pydantic, jsonschema, Pillow 등)
- 화면 없는 리눅스에서 렌더하려면 EGL 라이브러리(소프트웨어 렌더)가 필요합니다: `apt-get install libegl1 libgl1-mesa-dri`
- `interior3d assemble`은 계획을 JSON으로 넘기므로 Blender 쪽에는 이 저장소의 `src/`만 있으면 됩니다(표준 라이브러리 + bpy).
