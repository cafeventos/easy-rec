# Easy Rec

Add-on do NVDA que grava tutoriais em arquivos WAV: somente o NVDA, NVDA e microfone, ou todos os sons do computador.

O manual está em [addon/doc/pt_BR/readme.html](addon/doc/pt_BR/readme.html).

## Desenvolvimento

- `python build.py` gera o instalador em `dist`. Precisa do `msgfmt`, do GNU gettext.
- `python -m unittest discover tests` testa a mixagem, a medição do atraso e a redução de ruído.
- A cada envio ao GitHub, o add-on é testado em Windows, dentro do NVDA mais antigo compatível e do atual, com uma placa de som virtual.

Licença: GNU GPL versão 2 ou posterior.
