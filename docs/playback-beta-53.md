# RLN Music Player Global 1.2.1 Beta · build 53

La base è il commit `4655e4a3b40d2818e359807fb0c54abfe5805c4a`. L'archivio sorgente di quella revisione e quello del run firmato Global 52 hanno lo stesso blob Git `68f3be8cdc9040d2377d0bd294ee01ad32d136ec`. Il package resta `com.rln.musicplayer`. Il workflow beta usa il certificato Global ufficiale e carica solo artefatti interni, dopo firma, verifica delle quattro ABI e installazione di prova.

## Coppia di prova

| Artefatto | Configurazione |
|---|---|
| `RLN-Global-1.2.1-build53-beta.apk` | P0 e fallback anticipato dopo 1.000 ms |
| `RLN-Global-1.2.1-build53-control.apk` | P0 e sequenza originale di risoluzione |

Entrambi hanno `versionCode=53` e `versionName=1.2.1-beta`. Il controllo conserva P0 per rendere confrontabili i report. Sul dispositivo Android, accedere a GitHub nel browser e scaricare gli artefatti del run verificato. GitHub li consegna come ZIP. Aprire **File → Download**, estrarre lo ZIP e toccare l'APK della modalità desiderata. Se Android lo richiede, consentire temporaneamente **Installa app sconosciute** al solo gestore file affidabile usato per aprire l'APK. Confermare **Aggiorna** o **Installa**, quindi revocare il permesso. Per cambiare modalità, aprire l'altro APK nello stesso profilo e installarlo sopra quello corrente, senza disinstallare l'app o cancellarne i dati. Se Android rifiuta il pacchetto, fermarsi e conservare l'installazione esistente. Il run verifica certificato e checksum prima di caricare gli artefatti. La configurazione Gradle ordinaria mantiene 1.2.0 build 52 e ignora l'attivazione P1 senza `rlnPlaybackBeta=true`.

## Raccolta su dispositivo

1. Usare un dispositivo di prova o un profilo di test e fare un backup iniziale. Tenere uguali rete, account di prova, sorgenti autorizzate, qualità, uscita audio e stato delle cache. Accertarsi che la stessa rendition venga scelta nelle due modalità. Nei blocchi mirati a P1, includere tentativi che mostrano sia `PREFERRED` sia `FALLBACK` e tenere separati i casi con scelta manuale o cache hit.
2. Alternare blocchi control/beta e beta/control, idealmente almeno tre per modalità. Usare 30 brani distinti per blocco senza byte già in cache e ripetere il test su cache calda. Tenere separati i casi processo freddo, servizio attivo e cambio brano. Per azzerare solo la cache audio, usare **Impostazioni → Downloads and storage → Clear song cache** sul dispositivo di prova. Evitare di cancellare i dati dell'app.
3. Misurare il tempo dal comando al primo audio con una registrazione esterna sincronizzata. Nel report incrociare `RESOLUTION`, `PREFERRED_END`, `FALLBACK_END`, `FIRST_BYTE`, `PLAYER_READY`, `PLAYER_PLAYING` e `SINK_ADVANCING` mediante lo stesso `attempt`. `FIRST_BYTE` è la prima lettura positiva del DataSource, che può provenire da cache o manifest. `SINK_ADVANCING` è un segnale del sink e non misura l'uscita acustica.
4. Riportare mediana, p95, numero di tentativi e timeout, errori di riproduzione, 429, retry e richieste per modalità. Per catturare la coda delle latenze, tenere i fallimenti nel denominatore e riportarli a parte dai tempi dei tentativi riusciti. Annotare PSS e rebuffer se disponibili.
5. Dopo ogni blocco breve, aprire **Impostazioni → Informazioni / About → Help → Export diagnostics**, oppure cercare **Export diagnostics** nella ricerca delle impostazioni. Salvare il testo tramite il selettore Android e identificare il file come beta o control. Il buffer è limitato. Controllare i dettagli del dispositivo e dell'ascolto prima della condivisione.

## Aggiornamento e ritorno sicuro

Prima di installare la beta, salvare **Impostazioni → Downloads and storage → Backup → Export data** e custodire il JSON fuori dall'app. Il backup copre impostazioni, cronologia, preferiti e playlist. Non garantisce il ripristino di coda, download, cache, credenziali o dati di altri servizi.

Per disattivare P1 conservando i dati, installare in sede il **control 53** firmato e verificato. Per tornare a una release stabile, usare una release Global con lo stesso package e certificato, `versionCode` almeno 53 (preferibilmente 54 o superiore) e compatibilità dei dati con la beta verificata dal manutentore. Installarla sopra la beta, senza disinstallare né cancellare i dati. Android rifiuta normalmente l'installazione della build 52 sopra la 53. Se l'unica stabile disponibile è la 52, restare sul controllo 53 o usare un dispositivo separato per la stabile. Disinstallare e ripristinare il JSON non è un ritorno senza perdita di dati.

## Lint e SDK

AGP 8.10.1 può interrompere il lint prima dell'analisi perché `SimplePlatformLookup.platformFromSourceProp` interpreta `AndroidVersion.ApiLevel=37.0` come intero. Il workflow prova prima il lint di release e conserva il log. Solo in presenza di questa eccezione specifica prosegue l'assemblaggio senza lint di release. Gli altri errori di lint bloccano il run. Restano `compileSdk=37.0`, `targetSdk=36` e `minSdk=26`.
