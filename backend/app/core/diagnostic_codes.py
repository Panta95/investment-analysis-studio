"""Descriptions are application-owned; provider messages never enter reports."""

CATALOG = {
    "internal_error": (
        "Errore interno del server",
        "Consultare la catena delle cause e gli eventi della stessa richiesta.",
    ),
    "client.render": (
        "Errore di visualizzazione",
        "Consultare il file e la posizione del codice del browser.",
    ),
    "client.exception": (
        "Errore JavaScript",
        "Consultare il tipo e la posizione del codice del browser.",
    ),
    "client.rejection": (
        "Operazione browser non gestita",
        "Consultare il tipo e la posizione del codice del browser.",
    ),
    "client.network": (
        "Collegamento al server fallito",
        "Verificare il collegamento e la disponibilità del server.",
    ),
    "client.response": (
        "Risposta del server illeggibile",
        "Consultare gli eventi della richiesta collegata.",
    ),
    "client.http": (
        "Risposta di errore senza passare dall'app",
        (
            "Lo stato HTTP viene dal proxy o dal server spento: verificare che il"
            " backend sia in esecuzione e i tempi di risposta della richiesta."
        ),
    ),
    "invalid_input": (
        "Dati della richiesta rifiutati (422)",
        (
            "I campi rifiutati e il tipo di errore sono nell'evento: confrontarli"
            " con lo schema della rotta e con ciò che invia il frontend."
        ),
    ),
    "forbidden": (
        "Operazione non permessa (403)",
        "Consultare la posizione nel codice e i permessi dell'utente o del token.",
    ),
    "conflict": (
        "Conflitto con lo stato dei dati (409)",
        "Consultare la posizione nel codice; di norma il client rilegge e ripete.",
    ),
    "too_many_attempts": (
        "Troppi tentativi (429)",
        "Attendere prima di ripetere l'operazione.",
    ),
    "client.handled": (
        "Errore segnalato nell'interfaccia",
        "Consultare gli eventi della richiesta collegata.",
    ),
    "automation.item_completed": (
        "Acquisizione automatica fallita: dettaglio storico incompleto",
        "Ripetere l'operazione per raccogliere entità e causa.",
    ),
    "request.interrupted": (
        "Risposta interrotta",
        "Verificare gli errori correlati e la connessione del client.",
    ),
    "invalid_request": (
        "Richiesta applicativa non valida",
        "Verificare i dati inseriti e le condizioni richieste dall'operazione.",
    ),
    "network": (
        "Collegamento al provider fallito",
        "Verificare rete e disponibilità del provider.",
    ),
    "timeout": (
        "Tempo di attesa superato",
        "Riprovare e verificare i tempi del provider.",
    ),
    "authentication": (
        "Verifica di accesso richiesta",
        "Verificare la sessione del provider e l'esito del tentativo successivo.",
    ),
    "rate_limit": (
        "Limite di richieste raggiunto",
        "Attendere prima di ripetere il download.",
    ),
    "not_found": ("Risorsa non trovata", "Verificare l'identificativo e il listing."),
    "empty_data": (
        "Nessun dato utilizzabile ricevuto",
        "Verificare la disponibilità dei dati per lo strumento.",
    ),
    "invalid_data": (
        "Dati respinti dalla validazione",
        "Consultare regola, campo e data nei dettagli; la cache precedente è conservata.",
    ),
    "unsupported": (
        "Operazione non supportata",
        "Verificare le capacità del provider per questo strumento.",
    ),
    "provider_error": (
        "Operazione del provider fallita",
        "Consultare la catena delle cause e ripetere con debug se necessario.",
    ),
    "operation_error": (
        "Operazione non riuscita",
        "Consultare attività, entità e dettagli correlati.",
    ),
    "backup_failed": (
        "Backup automatico non riuscito",
        "Verificare cartella e spazio in Utenti e profili › Backup, poi creare un backup a mano.",
    ),
    "calendar_error": (
        "Calendario non utilizzabile",
        "Verificare il calendario configurato per lo strumento.",
    ),
    "http_server_error": (
        "Errore del server",
        "Consultare gli eventi della stessa richiesta.",
    ),
    "http_client_error": (
        "Richiesta rifiutata",
        "Verificare parametri, sessione e permessi della richiesta.",
    ),
    "api_not_found": (
        "API non trovata",
        "Verificare che frontend e backend appartengano alla stessa versione.",
    ),
    "static_not_found": (
        "Risorsa statica non trovata",
        "Verificare build frontend e cache del browser.",
    ),
    "holdings_download_paused": (
        "Download holdings in pausa",
        "Riprendere i download dalla scheda quando necessario.",
    ),
    "holdings_not_applicable": (
        "Holdings non previste",
        "Scelta esplicita sulla scheda; CSV e snapshot locali restano disponibili.",
    ),
    "legacy_warning": (
        "Avviso storico: dettaglio non disponibile",
        "Ripetere l'operazione con la nuova raccolta diagnostica.",
    ),
    "unclassified_warning": (
        "Avviso applicativo non classificato",
        "Consultare l'area indicata e completare il catalogo diagnostico.",
    ),
}


def describe(code):
    from app.core.warning_catalog import WARNING_CATALOG

    if code in WARNING_CATALOG:
        entry = WARNING_CATALOG[code]
        return {k: entry[k] for k in ("title", "action", "level", "category")}
    title, action = CATALOG.get(
        code, ("Segnalazione applicativa", "Consultare codice e dettagli correlati.")
    )
    return {"title": title, "action": action}
