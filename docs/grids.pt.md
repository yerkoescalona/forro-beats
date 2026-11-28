# Grids de batidas no Mixxx

## Primeira vez: uma prévia

O Mixxx pode ficar aberto: a prévia só lê a biblioteca.

```bash
forro-beats mixxx --model ~/models/forro-ft1.ckpt --limit 5
```

Ele procura a biblioteca em `~/.mixxx/mixxxdb.sqlite` e, se não achar, na do Flatpak,
`~/.var/app/org.mixxx.Mixxx/.mixxx/mixxxdb.sqlite`. Se a sua está em outro lugar (`--settings-path` do
Mixxx), acrescente `--db /caminho/para/mixxxdb.sqlite`. Cada música é analisada uma vez, o que leva
alguns segundos por música num CPU. Os resultados ficam guardados em `~/.cache/forro-beats/beats`,
então as próximas execuções são rápidas.

A execução mostra o que faria em cada música, um resumo e o caminho de um CSV com o plano em
`~/.cache/forro-beats/plans` (abre em qualquer planilha). Nada é gravado.

Tudo isso foi usado e testado só no Linux (Debian 13). No Windows e no macOS (não testados), a
biblioteca, o cache e os planos são procurados onde esses sistemas os guardam (veja a
[instalação](install.md)).

Para filtrar:

- `--only "feira de mangaio" "sao joao"`: músicas cujo nome de arquivo contém um desses textos.
  Maiúsculas e acentos são ignorados.
- `--under ~/Music/forro`: músicas dentro de uma pasta.
- `--limit N`: as primeiras N músicas que sobram depois dos outros filtros.

## Gravar

Feche o Mixxx e rode o mesmo comando com `--apply`:

```bash
forro-beats mixxx --model ~/models/forro-ft1.ckpt --only "feira de mangaio" --apply
```

Ele se recusa a gravar enquanto o Mixxx está aberto, ou quando não consegue verificar isso. Antes de
gravar, faz um backup somente leitura numa pasta `forro-beats-backups` ao lado da biblioteca (ou em
`backup_dir` da configuração, ou em `--backup-dir`). Depois grava todos os grids numa só transação e
salva um registro de mudanças (um arquivo `.jsonl` com cada valor antigo e novo) ao lado do plano. Uma
música cujo grid mudou entre o plano e a gravação (porque você o editou no Mixxx nesse meio-tempo, por
exemplo) é pulada, com o motivo na tela; as outras são gravadas. Acrescente `--lock` para travar o BPM
das músicas gravadas, assim o Mixxx não os substitui. Se o Mixxx estiver configurado para reanalisar
as músicas quando as configurações do analisador mudam, aparece um aviso que sugere `--lock`.

Cada grid gravado leva uma impressão digital de si mesmo no `beats_sub_version` do Mixxx
(`beat_this=MODEL|forro_beats=VERSION|sha=...`). Numa execução seguinte, ela é comparada com o grid
guardado: se batem, o grid ainda é exatamente o que o forro-beats gravou e é trocado pelo novo; se não
batem, você o editou no Mixxx, e ele é mantido.

## Desfazer

A gravação mostra os comandos exatos. Com o Mixxx fechado:

```bash
forro-beats mixxx-undo ~/.cache/forro-beats/plans/mixxxdb-20261029-210000-123456-apply.jsonl
```

Isso devolve os valores antigos do registro de mudanças, música por música, onde o grid ainda é o que o
forro-beats gravou; as músicas que você mudou no Mixxx depois são puladas e listadas. Ele faz um backup
antes e grava o seu próprio registro de mudanças.

Para voltar a biblioteca inteira ao estado do backup, incluindo qualquer outra coisa que você mudou no
Mixxx depois dele:

```bash
forro-beats mixxx-restore ~/.mixxx/forro-beats-backups/mixxxdb-20261029-210000.sqlite
```


## O que ele pula, e por quê

| Motivo | Por quê |
|---|---|
| file not found | a biblioteca aponta para um arquivo que não existe |
| unsupported format | só MP3, FLAC, WAV e AIFF: para outros formatos, a diferença entre o decodificador do Mixxx e o que o Beat This! usa é desconhecida |
| decoder offset unknown | um MP3 sem cabeçalho LAME (veja abaixo); `--mp3-lag-frames N` define a diferença à mão |
| BPM locked | você travou a música no Mixxx; `--include-locked` substitui mesmo assim |
| unchanged | o grid guardado é exatamente o que o forro-beats gravaria |
| written by forro-beats with model M, kept | o forro-beats já gravou este grid antes com outro modelo; `--replace-other-models` o substitui. Edições à mão nesses grids não podem ser detectadas, então a opção substitui essas também |
| moved half a beat after forro-beats wrote it, kept | o grid que o forro-beats gravou (mesmo modelo) agora está meia batida deslocado, então você o moveu de propósito; `--include-edited` substitui mesmo assim |
| edited in Mixxx after forro-beats wrote it | o forro-beats já gravou esta música com o mesmo modelo e o grid não é mais o que ele gravou, então você provavelmente o corrigiu à mão; `--include-edited` substitui mesmo assim |
| current grid already agrees | um grid que o forro-beats não gravou (ou que você editou) já coincide com o novo (medida F ≥ 0.9 dentro de 70 ms); `--max-agreement` muda o limite |
| halving gave an irregular grid | veja abaixo |

Um grid que o forro-beats gravou com o mesmo modelo e que ninguém mudou depois é substituído sempre que
o novo for diferente, por mais que os dois coincidam ("replacing an older forro-beats grid"). Grids
gravados antes de existir a impressão digital são reconhecidos reconstruindo-os: um que só difere porque
a regra da metade agora decide de outro jeito ("replacing a forro-beats grid: halving changed"), ou só
por batidas antes da primeira ou depois da última batida nova ("replacing an older forro-beats grid
(edges only)"), também é substituído.

Os resultados do Beat This! ficam guardados por modelo e pelo conteúdo do áudio, não por arquivo:
mudar as tags ou mover um arquivo mantém as batidas já calculadas.

**Andamento:** se o Beat This! conta mais de 130 BPM, a música é tratada como um xote contado em dobro e
gravada na metade do andamento: pela regra prática do autor, ninguém dança forró acima de 130 BPM.
`--halve-above` muda o limite. Se pegar uma batida sim, outra não, não der um grid regular na metade do
andamento (uma valsa, por exemplo), a música é pulada.

## A diferença do MP3

O Mixxx 2.5 decodifica MP3 com a libmad no Linux, onde isso foi medido. A versão para Windows (não
testada aqui) também é configurada com a libmad. A libmad mantém o atraso do codificador
e o atraso do decodificador no começo do arquivo. O Beat This! lê o áudio com a libsndfile, que remove
os dois. Por isso a mesma batida fica cerca de 23 a 25 ms mais tarde no Mixxx. O forro-beats lê o
atraso do codificador no cabeçalho LAME de cada arquivo e desloca o grid por esse atraso mais 529
amostras. FLAC, WAV e AIFF não precisam de deslocamento. Isso foi conferido com diferenças medidas por
correlação cruzada das duas decodificações em 394 MP3s, todos codificados pelo ffmpeg (`Lavc61.19`)
com atraso de 576: todos bateram. Arquivos codificados pelo próprio LAME não foram testados.
