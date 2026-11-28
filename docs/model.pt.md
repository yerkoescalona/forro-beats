# O modelo forro-ft1

O `forro-ft1` é o [Beat This!](https://github.com/CPJKU/beat_this) (o checkpoint `final0`) ajustado
para forró. Assim ele conta forró, baião e xote no andamento em que se dança, em vez de seguir o
triângulo e dobrar o andamento.

| | |
|---|---|
| Download | [Zenodo, DOI 10.5281/zenodo.24629152](https://doi.org/10.5281/zenodo.24629152) ([arquivo direto](https://zenodo.org/records/24629152/files/forro-ft1.ckpt?download=1)) |
| Arquivo | `forro-ft1.ckpt`, 81 MB (20.3 M parâmetros, checkpoint do PyTorch Lightning: pesos e hiperparâmetros, sem o estado do otimizador) |
| SHA-256 | `455c7f4e204d8bf89609136c0187a8a82968347bb4d0462bbd2dc708384ecbcb` |
| Modelo base | Beat This! `final0` (Foscarin, Schlüter, Widmer, ISMIR 2024) |
| Marcações de treino | 75 gravações de forró, baião e xote, com as batidas marcadas de ouvido: 47 de treino, 9 de validação, 19 de teste. As marcações são batidas marcadas à mão (taps), batidas de rastreador ouvidas e conferidas, e grids de xote pela metade, conferidos |
| Licença | MIT, como o código e os pesos do Beat This! |

## Resultados nas 19 músicas de teste separadas

| Modelo | Medida F das batidas | Andamento certo |
|---|---|---|
| Beat This! `final0` | 0.912 | 15 de 19 |
| `forro-ft1` | 0.945 | 19 de 19 |

Com a música a 70 % da velocidade, o `final0` acerta o andamento em 3 de 19 músicas e o `forro-ft1`
em 15: o modelo ajustado conta músicas de cerca de 60 a 135 BPM no andamento lento, o da dança.

## Limites conhecidos

- Numa biblioteca de 963 músicas de forró do Spotify, o modelo ainda muda o andamento da contagem
  por 4 s ou mais em 297 músicas (em geral dobra por alguns compassos). O montador de grids do
  forro-beats corrige a maioria desses casos quando grava os grids.
- No xote, a primeira batida do compasso é ambígua até para quem marcou as músicas, então os
  tempos fortes (primeira batida do compasso) no xote não são confiáveis.
- O conjunto de teste é pequeno (19 músicas) e vem da biblioteca de uma só pessoa; a variação entre
  sementes de treino não foi medida.

## Uso

```bash
curl -L -o forro-ft1.ckpt "https://zenodo.org/records/24629152/files/forro-ft1.ckpt?download=1"
sha256sum forro-ft1.ckpt   # compare with the SHA-256 above
forro analyze --with beats --model forro-ft1.ckpt FILES...
forro-beats mixxx --model forro-ft1.ckpt        # write grids into a Mixxx library
```

ou direto com o Beat This!: `Audio2Beats(checkpoint_path="forro-ft1.ckpt", device="cpu", dbn=False)`.

## Dados de treino

As gravações são lançamentos comerciais e não são distribuídas. Como o próprio Beat This!, o modelo
foi treinado com áudio protegido por direitos autorais; avalie se isso importa para o seu uso.
