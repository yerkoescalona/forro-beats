# Instalação

O forro-beats foi usado e testado só no Linux (Debian 13), com o Mixxx 2.5 e 2.6.

## Instalar no Linux

Você precisa do [uv](https://docs.astral.sh/uv/). Há três instalações:

- **com `[beats]`**: tudo, incluindo o Beat This! e o PyTorch (CPU), então o download é grande.
  Necessária para analisar áudio (`forro-beats beats`, `forro analyze --with beats` e `forro-beats mixxx`
  sem `--beats-dir`). `[inference]` é o nome antigo do mesmo extra e ainda funciona.
- **básica** (sem extra): ler e gravar bibliotecas do Mixxx, `forro doctor` e `forro-beats mixxx
  --beats-dir` com batidas calculadas em outro lugar. Sem PyTorch. Use esta num notebook ou num
  computador que só aplica grids.
- **com `[stems]`**: Demucs, PyTorch (CPU) e mutagen, para `forro analyze --with stems`. Combine
  extras assim: `[beats,stems]`. Também precisa do ffmpeg (com ffprobe) no PATH.

```bash
uv tool install --python 3.13 "/caminho/para/forro_beats-0.1.0-py3-none-any.whl[beats]"
forro-beats --help
```

Tire o `[beats]` para a instalação básica. Num notebook ou em qualquer outro ambiente Python,
`pip install forro_beats-0.1.0-py3-none-any.whl` faz a instalação básica. Um comando que precisa de um
modelo, sem o extra, para com uma mensagem que diz qual extra instalar.

Se o terminal não encontrar `forro-beats`, rode `uv tool update-shell` e abra um terminal novo. O
Python 3.13 é a versão testada. O pacote instala dois nomes para o mesmo comando: `forro-beats` e o
mais curto `forro`.

Para usar um checkpoint ajustado (por exemplo `forro-ft1.ckpt`), copie-o para qualquer pasta e passe-o
com `--model`. Sem `--model`, o modelo padrão do Beat This!, `final0`, é baixado no primeiro uso.

Onde o forro-beats procura e guarda os seus arquivos no Linux:

| O quê | Onde |
|---|---|
| Biblioteca do Mixxx | `~/.mixxx/mixxxdb.sqlite` e, se não houver, a do Flatpak, `~/.var/app/org.mixxx.Mixxx/.mixxx/mixxxdb.sqlite` |
| Configuração | `~/.config/forro/config.toml` |
| Catálogo | `~/.local/share/forro/catalog.sqlite` |
| Cache de batidas, planos, registros de mudanças | `~/.cache/forro-beats` |

## Windows e macOS (não testados)

!!! warning "Não testado"
    O forro-beats não foi testado no Windows nem no macOS: nada dele foi executado lá. O código tem
    partes para eles (onde ficam a biblioteca do Mixxx e os outros arquivos, como verificar se o Mixxx
    está aberto, a leitura da versão do Mixxx com o PowerShell), mas nenhuma delas foi experimentada.
    Use uma cópia da sua biblioteca e espere problemas.

No Windows (não testado), no PowerShell:

```powershell
uv tool install --python 3.13 "C:\path\to\forro_beats-0.1.0-py3-none-any.whl[beats]"
forro-beats --help
```

Se o PowerShell não encontrar `forro-beats`, rode `uv tool update-shell` e abra um terminal novo.

| O quê | Windows (não testado) | macOS (não testado) |
|---|---|---|
| Biblioteca do Mixxx | `%LOCALAPPDATA%\Mixxx\mixxxdb.sqlite` | `~/Library/Containers/org.mixxx.mixxx/Data/Library/Application Support/Mixxx/mixxxdb.sqlite` e, se não houver, `~/Library/Application Support/Mixxx/mixxxdb.sqlite` |
| Configuração | `%APPDATA%\forro\config.toml` | `~/.config/forro/config.toml` |
| Catálogo | `%LOCALAPPDATA%\forro\catalog.sqlite` | `~/.local/share/forro/catalog.sqlite` |
| Cache de batidas, planos, registros de mudanças | `%LOCALAPPDATA%\forro-beats` | `~/.cache/forro-beats` |

Para saber se o Mixxx está aberto, ele usa o `tasklist` no Windows (não testado) e o `pgrep` no macOS
(não testado); no Linux, o `/proc`, que também mostra qualquer outro programa com a biblioteca aberta.
