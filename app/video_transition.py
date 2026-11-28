"""Sample the requested effect in the exported video; never infer motion from source tags."""
from fractions import Fraction
from math import ceil

from PIL import Image, ImageChops

from .workspace.sandbox import WorkspaceError


def sample_times(media, start, length):
    stream = next((s for s in media['streams'] if s.get('codec_type') == 'video'), {})
    try:
        fps = float(Fraction(stream.get('avg_frame_rate') or stream.get('r_frame_rate', '0')))
        duration = float(stream.get('duration') or media['format']['duration'])
    except (KeyError, ValueError, ZeroDivisionError):
        raise WorkspaceError('Cannot determine video frame rate or duration for transition inspection.') from None
    if not fps > 0 or start + length > duration + 0.000001:
        raise WorkspaceError('Choose a transition window within the video stream duration.')
    first = ceil(start * fps - 1e-7)
    after = ceil((start + length) * fps - 1e-7)
    if after - first < 3:
        raise WorkspaceError('This window spans fewer than three video frames; motion cannot be distinguished from a cut.')
    frames = sorted({max(0, first-1), first, (first+after-1)//2, after-1, after})
    return [max(0, round(i/fps - .00001, 6)) for i in frames if i/fps < duration-1e-7]


def compare_frames(work, times):
    changes = []
    previous = None
    for i, t in enumerate(times):
        with Image.open(work / f'frame{i}.jpg') as image:
            current = image.convert('RGB')
        if previous is not None:
            r, g, b = ImageChops.difference(previous, current).split()
            hist = ImageChops.lighter(ImageChops.lighter(r, g), b).histogram()
            percent = 100 * sum(hist[16:]) / sum(hist)
            changes.append({'from_s': times[i-1], 'to_s': t, 'changed_percent': round(percent, 3)})
        previous = current
    changing = sum(pair['changed_percent'] >= 0.1 for pair in changes)
    observation = ('no_visible_change' if not changing else
                   'single_step' if changing == 1 else 'change_across_multiple_intervals')
    return {'observation': observation, 'intervals': changes,
            'interpretation': 'Decoded pixels, not timeline instructions. A single step is consistent with a cut, not proof of a fade. '
                              'Compare the intended subject in the attached frames; other motion can change pixels and subtle effects may be missed.'}
