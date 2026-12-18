# Konzept: Feedback ohne GitHub-Konto

Status: Entwurf, noch nicht umgesetzt.

Ziel (Nutzerwunsch, 2026-12-18): Nutzer der Android-App und des Desktop-Clients sollen **ohne GitHub-Konto** Feedback einreichen können; daraus soll per GitHub-API ein Issue in `fla-rion/TeamTalk-VO-Client` entstehen.

**Why:** Zielgruppe sind blinde/sehbehinderte TeamTalk-Nutzer; ein GitHub-Konto ist eine Hürde.

**Stand:** Noch nichts gebaut, Weg nicht entschieden. Ein GitHub-Token darf nie in App oder Desktop-Paket stehen (auslesbar). Optionen, die besprochen wurden:
1. Zwischenserver (Cloudflare Worker oder auf git.leons.cc) mit Token nur für „Issues: read/write" in diesem einen Repo; Ratenbegrenzung, Größenlimit, Honeypot, Label `feedback-app`. Der Nutzer muss Konto/Token selbst anlegen und eintragen.
2. Webhook bei Automatisierungsdienst (Pipedream, Make, Zapier, n8n Cloud) legt das Issue an; kein eigener Server, aber Webhook-Adresse in der App ist missbrauchbar; Prüfung/Limit im Workflow.
3. Mailto-Weg an eigene Feedback-Adresse (kein Spam im Repo, Issues von Hand oder per Dienst).
4. Formular-Dienst (Tally, Google Forms, Formspree, Web3Forms) im Browser.
5. Feedback über TeamTalk an einen Bot (braucht dauerhaft laufenden Bot).
6. Nur mit GitHub-Konto: vorausgefüllter „Neues Issue"-Link oder OAuth-Gerätecode-Login.

Empfehlung von mir: Weg 2 (Webhook-Dienst) mit einfacher Prüfung, Mailweg als Rückfall ohne Netz. Offene Frage an den Nutzer: welchen Weg/Dienst, ggf. vorhandene Konten.

**How to apply:** Formular mit Kategorie, Text, optional Version/Gerät (nur wenn angehakt). Hinweis „Text wird öffentlich sichtbar". Nie Passwörter, Serverdaten, Chatinhalte oder Mailadresse automatisch ins Issue. Zugangsdaten gibt der Nutzer selbst ein, nicht über mich. Siehe CLAUDE.md.
