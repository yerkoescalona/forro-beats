"""Demucs separation of audio decoded with libsndfile, so the stems stay on the source's timeline."""

import os
from pathlib import Path

from forro_beats.stems import StemError

SOURCES = ("drums", "bass", "other", "vocals")


class DemucsSeparator:
    """Called with (audio file, folder): writes mix.wav (the libsndfile decode) and one WAV per Demucs
    source into the folder, float at the file's sample rate, and returns {name: path}."""

    def __init__(self, model_name: str = "htdemucs"):
        self.model_name = model_name
        self._model = None

    def model(self):
        if self._model is None:
            import torch
            from demucs.pretrained import get_model

            if os.environ.get("OMP_NUM_THREADS", "").isdigit():
                torch.set_num_threads(max(1, int(os.environ["OMP_NUM_THREADS"])))
            model = get_model(self.model_name)
            model.eval()
            if tuple(model.sources) != SOURCES:
                raise StemError(f"Demucs model {self.model_name} gives {', '.join(model.sources)}; a stem file "
                                f"needs {', '.join(SOURCES)}")
            self._model = model
        return self._model

    def __call__(self, path: Path, folder: Path) -> dict[str, Path]:
        import julius
        import numpy as np
        import soundfile as sf
        import torch
        from demucs.apply import apply_model

        model = self.model()
        try:
            audio, sr = sf.read(str(path), dtype="float32", always_2d=True)
        except (RuntimeError, OSError) as e:  # soundfile's LibsndfileError is a RuntimeError
            raise StemError(f"cannot decode {path}: {e}") from e
        if audio.shape[1] == 1:
            audio = np.repeat(audio, 2, axis=1)
        elif audio.shape[1] != 2:
            raise StemError(f"{audio.shape[1]} channels; a stem file is stereo")
        wav = torch.from_numpy(audio.T.copy())
        x = julius.resample_frac(wav, sr, model.samplerate) if sr != model.samplerate else wav
        ref = x.mean(0)
        x = (x - ref.mean()) / ref.std()
        with torch.no_grad():
            out = apply_model(model, x[None], device="cpu", shifts=1, split=True, overlap=0.25,
                              progress=False)[0]
        out = out * ref.std() + ref.mean()
        if sr != model.samplerate:
            out = julius.resample_frac(out, model.samplerate, sr)
        out = out[..., : audio.shape[0]]
        if out.shape[-1] < audio.shape[0]:
            out = torch.nn.functional.pad(out, (0, audio.shape[0] - out.shape[-1]))
        data = {"mix": audio, **{name: out[i].numpy().T for i, name in enumerate(model.sources)}}
        paths = {}
        for name, samples in data.items():
            paths[name] = Path(folder) / f"{name}.wav"
            sf.write(str(paths[name]), samples, sr, subtype="FLOAT")
        return paths
