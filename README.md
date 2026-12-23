# Easy Rec

[English below](#english)

Complemento do NVDA que grava tutoriais em arquivos WAV. Foi feito para pessoas cegas que ensinam outras pessoas cegas.

- Grava somente o NVDA, o NVDA e o microfone, ou todos os sons do computador, com ou sem microfone.
- Se o som do headset vaza para o microfone, junta as duas vozes do NVDA em uma só.
- Reduz o ruído de fundo do microfone, como o zumbido da rede elétrica.
- Começa depois de três bipes. O mesmo atalho, NVDA+Shift+G, inicia e encerra a gravação.
- Grava em 44,1 kHz e 16 bits, mono ou estéreo.

Precisa do NVDA 2024.1 ou mais recente, no Windows 11 ou em uma versão recente do Windows 10.

**[Baixar a versão mais recente](https://github.com/cafeventos/easy-rec/releases/latest)**. Abra o arquivo `.nvda-addon` com o NVDA em execução, confirme a instalação e reinicie o NVDA. O manual está na Loja de complementos do NVDA, entre os complementos instalados, na ação Ajuda.

Encontrou um problema? [Conte aqui](https://github.com/cafeventos/easy-rec/issues). Informe as versões do Windows e do NVDA, a opção escolhida em "O que gravar" e o tipo de headset. No registro do NVDA (NVDA+F1), a linha que começa com "Easy Rec:" ajuda muito. Ela mostra a pasta das gravações, que pode ter o seu nome de usuário: apague essa parte antes de enviar.

## English

NVDA add-on that records tutorials in WAV files, made for blind people who teach other blind people.

- Records only NVDA, NVDA and the microphone, or all the sounds of the computer, with or without the microphone.
- If the sound of the headset leaks into the microphone, joins the two voices of NVDA into one.
- Reduces the background noise of the microphone, such as the hum of the mains.
- Starts after three beeps. The same shortcut, NVDA+Shift+G, starts and stops the recording.
- Records at 44.1 kHz, 16 bits, mono or stereo.

Requires NVDA 2024.1 or later, on Windows 11 or a recent version of Windows 10.

**[Download the latest version](https://github.com/cafeventos/easy-rec/releases/latest)**. Open the `.nvda-addon` file with NVDA running, confirm the installation and restart NVDA.

Found a problem? [Report it here](https://github.com/cafeventos/easy-rec/issues). Please include the versions of Windows and NVDA, the option chosen in "What to record" and the type of headset. The line starting with "Easy Rec:" in the NVDA log (NVDA+F1) helps a lot. It shows the recordings folder, which may contain your user name: remove that part before sending.

## Desenvolvimento / Development

- `python build.py`: gera o instalador em `dist` / builds the add-on into `dist`. Precisa do / needs `msgfmt` (GNU gettext).
- `python -m unittest discover tests`: testa a mixagem, a medição do atraso e a redução de ruído / runs the unit tests.
- A cada envio ao GitHub, o add-on é testado em Windows, dentro do NVDA mais antigo compatível e do atual / each push is tested on Windows, inside the oldest supported NVDA and the current one.

Licença / License: GNU GPL v2 ou posterior / or later.
