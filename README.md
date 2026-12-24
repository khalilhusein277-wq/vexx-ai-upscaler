# Vexx AI Upscaler — erster lauffähiger Web-App-Prototyp

Enthält:
- responsive Weboberfläche für iPhone und Desktop
- Registrierung und Login
- fünf kostenlose Verarbeitungsvorgänge pro Konto
- Admin-Konto über `ADMIN_EMAIL` und `ADMIN_PASSWORD`
- Stripe Checkout-/Webhook-Grundintegration für 2,99 €/Monat
- Upload und MP4-Ausgabe über FFmpeg (aktuell klassisches Hochskalieren, noch KEIN echtes KI-Super-Resolution)

## Wichtig
Dieser Stand ist ein Entwicklungsprototyp, noch kein öffentlich sicherheitsgeprüfter Produktionsdienst.
Die aktuelle Videoverarbeitung skaliert mit FFmpeg/Lanczos. Sie erzeugt keine echten KI-Details. Für echtes KI-Upscaling muss im nächsten Schritt ein GPU-Worker (z. B. Real-ESRGAN/Video-SR) angeschlossen werden.
Ein unbegrenztes 4K-Abo für 2,99 €/Monat kann hohe GPU-Kosten verursachen. Vor dem öffentlichen Start sollten Fair-Use-Limits, Uploadgrößen und Laufzeitlimits festgelegt werden.

## Lokal starten (Mac/Linux/Windows mit Docker)
1. Docker installieren.
2. `.env.example` nach `.env` kopieren und Werte ändern.
3. `docker compose up --build`
4. Im Browser `http://localhost:8000` öffnen.

Ohne Docker:
- Python 3.11+
- FFmpeg muss installiert und im PATH sein
- `pip install -r requirements.txt`
- `uvicorn app:app --host 0.0.0.0 --port 8000`

## Admin-Konto
Beim ersten Start wird ein Admin-Konto aus diesen Variablen angelegt:
- `ADMIN_EMAIL`
- `ADMIN_PASSWORD`

Ändere das Standardpasswort sofort. Verwende ein langes, einzigartiges Passwort.

## Stripe einrichten
1. Stripe-Konto erstellen.
2. In Stripe ein wiederkehrendes Produkt mit 2,99 EUR monatlich anlegen.
3. `STRIPE_SECRET_KEY` und `STRIPE_PRICE_ID` in `.env` eintragen.
4. Webhook-Endpunkt `/stripe/webhook` in Stripe konfigurieren und `STRIPE_WEBHOOK_SECRET` eintragen.
5. Webhook-Ereignisse `checkout.session.completed`, `customer.subscription.deleted` und `customer.subscription.updated` abonnieren.

Stripe-Testmodus verwenden, bevor echte Zahlungen aktiviert werden. Der Webhook ist für die Freischaltung maßgeblich; die Browseroberfläche allein kann kein Abo freischalten.

## Öffentliche Veröffentlichung
Nicht einfach den lokalen Entwicklungsserver ins Internet stellen. Für einen echten Start sind HTTPS, sichere Secrets, Backups, Datenschutz-/Impressum-/Widerrufsseiten, Malware-/Dateiprüfung, Rate-Limits, Monitoring und ein GPU-Worker nötig. Die App speichert Videos vorerst lokal im Container; für Produktion ist privater Objektspeicher empfehlenswert.


## Render-Deployment (für eine öffentliche Vorschau)
1. Dieses Projekt in ein privates GitHub-Repository hochladen.
2. Bei Render anmelden und "New > Blueprint" wählen.
3. Das GitHub-Repository verbinden und `render.yaml` verwenden.
4. Die abgefragten Werte `ADMIN_EMAIL`, `ADMIN_PASSWORD` und `BASE_URL` setzen.
5. Nach dem Deployment die von Render angezeigte HTTPS-Adresse als `BASE_URL` setzen und erneut deployen.

Hinweis: Render-Hosting mit dauerhaftem Speicher ist kostenpflichtig. GPU-KI-Verarbeitung ist in dieser Konfiguration noch nicht enthalten. Die öffentliche Version sollte erst nach Sicherheits-, Datenschutz- und Lasttests freigegeben werden.
