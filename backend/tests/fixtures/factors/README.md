# Fixture sintetiche delle fonti fattoriali

Valori inventati per le prove offline. Le intestazioni, gli identificativi e
le date iniziali riproducono il formato atteso dai parser.

- `ecb-estr.csv` contiene quattro giorni di indice con interessi negativi.
  Il test controlla la variazione relativa e le unità della serie BCE.
- `french-developed.csv` e `french-momentum.csv` contengono tre osservazioni
  mensili in percentuale con spazi irregolari. La sezione annuale serve a
  verificare che il parser si fermi dopo le osservazioni mensili.

I test costruiscono gli archivi ZIP in memoria. Usare soltanto valori
sintetici anche per le varianti con dati mancanti, duplicati o corrotti.
