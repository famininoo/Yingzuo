"""Bounded, fused preview and final paths. Uses only the starter's documented node API."""
import importlib.util
from pathlib import Path

helper = Path(__file__).resolve().parents[1] / 'deps/scripts/h3graph.py'
_spec = importlib.util.spec_from_file_location('yingzuo_starter_graph',helper)
starter = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(starter)


def build(spec, values, seed, prompt, refs=(), first=None, last=None, audios=(), prefix='preview'):
    mode=spec['mode']
    frames=round((values['duration']*24-5)/17)*17+5
    if not 73<=frames<=192:
        raise ValueError('本方案支持 73 至 192 帧。')
    if audios:
        prompt+='\n\n'+'\n'.join(
            f'<Audio {i}> is only the voice timbre for {a["character"]} in <Picture {a["picture"]}>. '
            'Use the scripted dialogue only.' for i,a in enumerate(audios,1))
    graph=starter.api_graph({'frames':frames,'seed':seed,'prompt':prompt},mode,prefix,
        {'images':refs,'audio_refs':[a['file'] for a in audios],'first':first,'last':last})
    low=values['steps']
    high=values['steps_high'] if mode!='draft' else 0
    if high:
        graph['sample']['inputs']['transition_step']=low
    graph['schedule']['inputs']['steps']=low+high
    starter.validate_layout(graph)
    width,height=starter.MODES[mode]['dims']
    return graph,{'duration':frames/24,'width':width,'height':height,'generated_frames':frames,'overlap':0,
                  'steps':low+high,'sampling_stage':'full','profile':mode}
