"""Local, versioned MinerU adapter for small raster crops. No PDF or API credentials."""
from importlib.metadata import version
import json
from pathlib import Path
import sys

from mineru_host import VERSION


def recognize(folder, count):
    if version('mineru') != VERSION:
        raise RuntimeError('MinerU 版本不匹配')
    from PIL import Image
    from mineru.config import VlmConfig
    from mineru.model.vlm.client import get_vlm_predictor
    from mineru.model.vlm.runtime import shutdown_cached_models

    config = VlmConfig(engine='llama-cpp', server_url='', max_concurrency=2)
    try:
        model, backend = get_vlm_predictor(config)
        if backend != 'llama-cpp-engine':
            raise RuntimeError('需要本地 MinerU 引擎')
        for start in range(0, count, 6):
            images = []
            for i in range(start, min(count, start+6)):
                with Image.open(folder / f'{i}.png') as im:
                    images.append(im.convert('RGB'))
            results = model.batch_recognize_text(images)
            for i, result in enumerate(results, start):
                text = result.strip() if isinstance(result, str) and len(result) < 4096 else ''
                (folder / f'{i}.json').write_text(json.dumps(text), encoding='utf-8')
    finally:
        shutdown_cached_models()


if __name__ == '__main__':
    recognize(Path(sys.argv[1]), int(sys.argv[2]))
