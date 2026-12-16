"""Create the per-run output folder and collect the engine's PDFs.

The source PDF is copied next to the run under a short name because the engine
names its output after the input file: long Chinese titles plus
``.no_watermark.zh-CN.mono.pdf`` would otherwise exceed Windows' path limit.
The copy also guarantees that an output directory equal to the source's
directory can never overwrite the original.
"""
import os
import re
import shutil
import time
import uuid
from pathlib import Path

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_STEM_LIMIT = 48


def safe_stem(name):
    stem = _INVALID.sub('_', str(name or 'document'))
    stem = ' '.join(stem.split()).strip(' .')
    return (stem or 'document')[:_STEM_LIMIT].strip(' .') or 'document'


def _writable(folder):
    probe = folder / ('.write-test-' + uuid.uuid4().hex)
    with probe.open('x', encoding='utf-8') as handle:
        handle.write('')
    probe.unlink()


def prepare(output_dir, source, now=None):
    """Create ``<outputDir>/<stem>_<timestamp>_<id>/`` and copy the source."""
    output_dir = Path(output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    _writable(output_dir)
    source = Path(source).resolve()
    stem = safe_stem(source.stem)
    stamp = time.strftime('%Y%m%d-%H%M%S', time.localtime(now))
    run_dir = output_dir / f'{stem}_{stamp}_{uuid.uuid4().hex[:6]}'
    for _ in range(5):
        try:
            run_dir.mkdir(parents=True, exist_ok=False)
            break
        except FileExistsError:
            run_dir = output_dir / f'{stem}_{stamp}_{uuid.uuid4().hex[:6]}'
    else:
        raise RuntimeError('无法创建输出目录，请更换输出位置后重试。')
    input_copy = run_dir / f'{stem}.pdf'
    shutil.copyfile(source, input_copy)
    return {
        'output_dir': output_dir,
        'run_dir': run_dir,
        'input': input_copy,
        'engine_dir': run_dir / '_engine',
        'stem': stem,
    }


def _move(source, target):
    source = Path(source) if source else None
    if source is None or not source.is_file():
        return None
    os.replace(source, target)
    return target


def collect(prepared, result, meta, *, output_format=None):
    """Require explicitly selected formats; retain partial-result support for legacy requests."""
    run_dir = Path(prepared['run_dir'])
    stem = prepared['stem']
    formats = ('mono', 'dual') if output_format in (None, 'both') else (output_format,)
    paths = {kind: result.get(kind) for kind in formats}
    if output_format is not None:
        for kind, path in paths.items():
            if (not path or not Path(path).is_file() or
                    not Path(path).resolve().is_relative_to(Path(prepared['engine_dir']).resolve())):
                raise RuntimeError(f'翻译进程未生成所选 PDF（{kind}）。')
    mono = _move(paths.get('mono'), run_dir / f'{stem}-mono.pdf')
    dual = _move(paths.get('dual'), run_dir / f'{stem}-dual.pdf')
    if not mono and not dual:
        raise RuntimeError('翻译进程结束但未生成 PDF。' + (('\n引擎输出：' + result['tail']) if result.get('tail') else ''))
    _cleanup(prepared)
    return {
        'output': str(mono) if mono else '',
        'dual': str(dual) if dual else '',
        'bytes': sum(path.stat().st_size for path in (mono, dual) if path and path.exists()),
    }


def discard(prepared):
    """Remove a run folder whose translation failed before producing PDFs."""
    run_dir = Path(prepared.get('run_dir') or '')
    if run_dir.name and run_dir.parent.name and run_dir.is_dir():
        shutil.rmtree(run_dir, ignore_errors=True)


def _cleanup(prepared):
    engine_dir = Path(prepared['engine_dir'])
    if engine_dir.is_dir():
        shutil.rmtree(engine_dir, ignore_errors=True)
    input_copy = Path(prepared['input'])
    if input_copy.exists():
        try:
            input_copy.unlink()
        except OSError:
            pass


def beside_source(request, translate, progress):
    """Run either engine privately. Only publish selected, completed PDFs."""
    import tempfile
    source = Path(request['pdf']).expanduser().absolute()
    if source.suffix.lower() != '.pdf' or not source.is_file():
        raise ValueError('请选择有效的 PDF 文件。')
    try:
        _writable(source.parent)
    except OSError as exc:
        raise ValueError('无法写入原文件所在位置，请检查文件夹权限。') from exc
    with tempfile.TemporaryDirectory(prefix='paper-translate-') as scratch:
        job = dict(request, outputDir=scratch, outputFormat=request.get('outputFormat', 'mono'))
        result = translate(job, progress)
        formats = {'mono': ['output'], 'dual': ['dual'], 'both': ['output', 'dual']}
        saved = {}
        try:
            for key in formats[job['outputFormat']]:
                path = Path(result[key]).resolve()
                if not path.is_relative_to(Path(scratch).resolve()) or not path.is_file():
                    raise ValueError('未找到译文 PDF。')
                label = '译文' if key == 'output' else '双语'
                with path.open('rb') as src:
                    if b'%PDF-' not in src.read(1024):
                        raise ValueError('译文 PDF 无效。')
                    src.seek(0)
                    # Never replace a user's file, even when two exports race.
                    for number in range(1,10001):
                        suffix = f'-{label}' + (f' ({number})' if number > 1 else '') + '.pdf'
                        stem = source.stem
                        while len((stem+suffix).encode('utf-8')) > 255:
                            stem = stem[:-1]
                        target = source.with_name(stem+suffix)
                        try:
                            handle = target.open('xb')
                        except FileExistsError:
                            continue
                        saved[key] = target
                        with handle:
                            shutil.copyfileobj(src,handle)
                        break
                    else:
                        raise FileExistsError('同名译文过多。')
        except BaseException:
            for path in saved.values():
                path.unlink(missing_ok=True)
            raise
        result.pop('mineru',None)
        result.update(output_dir=str(source.parent), output=str(saved.get('output','')),
                      dual=str(saved.get('dual','')))
        return result
