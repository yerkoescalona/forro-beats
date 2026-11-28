# forro-beats

Ferramentas que analisam gravações de forró e gravam os resultados no software de DJ.

## Por quê

A análise de batidas do Mixxx costuma seguir o triângulo ou a batida aberta e forte da zabumba, que é
a síncope. O grid sai no dobro do andamento ou fora do tempo. O forro-beats usa o
[Beat This!](https://github.com/CPJKU/beat_this) com regras próprias para forró, baião e xote. Num
teste com 10 músicas, ele acertou as batidas do compasso nas 10; o Mixxx 2.5, em nenhuma.

## O que ele faz

- **Grids de batida no Mixxx**, no andamento em que se dança (xote, baião e forró).
- **Stems** com o Demucs: um arquivo `Música.stem.mp4` ao lado de `Música.ogg`, que o Mixxx 2.6 toca
  separando bateria, baixo, voz e o resto.
- **Um catálogo por faixa**, identificado pelo ID do Spotify: playlists, energia e valência (Essentia),
  notas a partir das vezes que você ouviu cada música.
- **Escrita segura no Mixxx**: recusa se o Mixxx estiver aberto, faz backup, mostra uma prévia e pode
  desfazer.
- **`forro doctor`**: confere o computador e as bibliotecas do Mixxx antes de qualquer escrita.

## Como começar

```bash
pip install "forro-beats[beats] @ git+https://github.com/yerkoescalona/forro-beats"
forro doctor
forro-beats mixxx            # prévia: mostra o que mudaria
forro-beats mixxx --apply    # grava, com o Mixxx fechado
```

Comece pela [instalação](install.md) e depois veja os [grids de batidas no Mixxx](grids.md).

## O modelo forro-ft1

[![DOI do modelo](https://zenodo.org/badge/DOI/10.5281/zenodo.24629152.svg)](https://doi.org/10.5281/zenodo.24629152)

É o Beat This! ajustado com 75 gravações de forró, baião e xote marcadas de ouvido. Nas 19 músicas de
teste, ele acerta o andamento em 19 (o modelo original, em 15) e a medida F das batidas sobe de 0,912
para 0,945. O arquivo (81 MB, licença MIT) está no Zenodo:
[10.5281/zenodo.24629152](https://doi.org/10.5281/zenodo.24629152). Detalhes na
[página do modelo](model.md).

## Mais

Por enquanto, só a [instalação](install.md), os [grids de batidas no Mixxx](grids.md) e o
[modelo](model.md) estão em português. O resto aparece em inglês: [catálogo](catalog.md),
[analisadores](analyzers.md) e [sync entre computadores](sync.md), entre outros.

## Situação

Versão 0.1.0, licença MIT. Usado e testado só no Linux (Debian 13), com o Mixxx 2.5 e 2.6. O código
tem partes para Windows e macOS, mas elas não foram testadas: nada foi executado em nenhum dos dois
(veja a [instalação](install.md)). Espere mudanças.
