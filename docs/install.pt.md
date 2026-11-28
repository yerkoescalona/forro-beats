# Instalação

## Instalar no Windows

Você precisa do [uv](https://docs.astral.sh/uv/). Há duas instalações:

- **com `[beats]`**: tudo, incluindo o Beat This! e o PyTorch (CPU), então o download é grande.
  Necessária para analisar áudio (`forro-beats beats`, `forro analyze --with beats` e `forro-beats mixxx`
  sem `--beats-dir`). `[inference]` é o nome antigo do mesmo extra e ainda funciona.
- **básica** (sem extra): ler e gravar bibliotecas do Mixxx, `forro doctor` e `forro-beats mixxx
  --beats-dir` com batidas calculadas em outro lugar. Sem PyTorch. Use esta num notebook ou num
  computador que só aplica grids.
- **com `[stems]`**: Demucs, PyTorch (CPU) e mutagen, para `forro analyze --with stems`. Combine
  extras assim: `[beats,stems]`. Também precisa do ffmpeg (com ffprobe) no PATH.

No PowerShell:

```powershell
uv tool install --python 3.13 "C:\path\to\forro_beats-0.1.0-py3-none-any.whl[beats]"
forro-beats --help
```

Tire o `[beats]` para a instalação básica. Num notebook ou em qualquer outro ambiente Python,
`pip install forro_beats-0.1.0-py3-none-any.whl` faz a instalação básica. Um comando que precisa de um
modelo, sem o extra, para com uma mensagem que diz qual extra instalar.

Se o PowerShell não encontrar `forro-beats`, rode `uv tool update-shell` e abra um terminal novo. O
Python 3.13 é a versão testada. O pacote instala dois nomes para o mesmo comando: `forro-beats` e o
mais curto `forro`.

Para usar um checkpoint ajustado (por exemplo `forro-ft1.ckpt`), copie-o para qualquer pasta e passe-o
com `--model`. Sem `--model`, o modelo padrão do Beat This!, `final0`, é baixado no primeiro uso.
