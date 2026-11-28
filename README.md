# forro-beats

[![Model DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24629152.svg)](https://doi.org/10.5281/zenodo.24629152)

**[Português](#português)** · **[English](#english)**

## Português

**Documentação: https://yerkoescalona.github.io/forro-beats/pt/** · Modelo `forro-ft1` no Zenodo: [10.5281/zenodo.24629152](https://doi.org/10.5281/zenodo.24629152)

O **forro-beats** analisa gravações de forró e grava os resultados no software de DJ.

### Por quê

A análise de batidas do Mixxx costuma seguir o triângulo ou a batida aberta e forte da zabumba, que é
a síncope. O grid sai no dobro do andamento ou fora do tempo. O forro-beats usa o
[Beat This!](https://github.com/CPJKU/beat_this) com regras próprias para forró, baião e xote. Num
teste com 10 músicas, ele acertou as batidas do compasso nas 10; o Mixxx 2.5, em nenhuma.

### O que ele faz

- **Grids de batida no Mixxx**, no andamento em que se dança (xote, baião e forró).
- **Stems** com o Demucs: um arquivo `Música.stem.mp4` ao lado de `Música.ogg`, que o Mixxx 2.6 toca
  separando bateria, baixo, voz e o resto.
- **Um catálogo por faixa**, identificado pelo ID do Spotify: playlists, energia e valência (Essentia),
  notas a partir das vezes que você ouviu cada música.
- **Escrita segura no Mixxx**: recusa se o Mixxx estiver aberto, faz backup, mostra uma prévia e pode
  desfazer.
- **`forro doctor`**: confere o computador e as bibliotecas do Mixxx antes de qualquer escrita.

### Como começar

```bash
pip install "forro-beats[beats] @ git+https://github.com/yerkoescalona/forro-beats"
forro doctor
forro-beats mixxx            # prévia: mostra o que mudaria
forro-beats mixxx --apply    # grava, com o Mixxx fechado
```

### O modelo forro-ft1

[![DOI do modelo](https://zenodo.org/badge/DOI/10.5281/zenodo.24629152.svg)](https://doi.org/10.5281/zenodo.24629152)

É o Beat This! ajustado com 75 gravações de forró, baião e xote marcadas de ouvido. Nas 19 músicas de
teste, ele acerta o andamento em 19 (o modelo original, em 15) e a medida F das batidas sobe de 0,912
para 0,945. O arquivo (81 MB, licença MIT) está no Zenodo:
[10.5281/zenodo.24629152](https://doi.org/10.5281/zenodo.24629152). Detalhes na
[página do modelo](https://yerkoescalona.github.io/forro-beats/pt/model/).

### Mais

Em português: [instalação](https://yerkoescalona.github.io/forro-beats/pt/install/), [grids de batidas no Mixxx](https://yerkoescalona.github.io/forro-beats/pt/grids/) e
[o modelo](https://yerkoescalona.github.io/forro-beats/pt/model/). Ainda em inglês: [catálogo](https://yerkoescalona.github.io/forro-beats/pt/catalog/),
[analisadores](https://yerkoescalona.github.io/forro-beats/pt/analyzers/) e [sync entre computadores](https://yerkoescalona.github.io/forro-beats/pt/sync/).

Versão 0.1.0, [licença MIT](LICENSE).

## English

Tools that analyse forró recordings and write the results into DJ software: Beat This! beat grids
with forró-specific rules, Demucs stems that Mixxx 2.6 plays, and a catalog of per-track facts
synced into Mixxx libraries through a writer that refuses while Mixxx is open, backs up and can undo.

**Documentation: https://yerkoescalona.github.io/forro-beats/** · Model `forro-ft1` on Zenodo: [10.5281/zenodo.24629152](https://doi.org/10.5281/zenodo.24629152)

```bash
pip install "forro-beats[beats] @ git+https://github.com/yerkoescalona/forro-beats"
forro doctor
forro-beats mixxx            # dry run: shows what would change
forro-beats mixxx --apply    # writes, with Mixxx closed
```

The documentation sources are in `docs/` (MkDocs); preview them with
`uvx --with "mkdocs-material>=9.5,<10" --with "mkdocs-static-i18n>=1.2,<2" mkdocs serve`.

Version 0.1.0, [MIT licence](LICENSE). Optional extras install third-party software under their own
terms; see the [licence page](https://yerkoescalona.github.io/forro-beats/licence/).
