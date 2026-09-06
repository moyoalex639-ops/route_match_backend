# WhatsApp Bot Setup (Meta Cloud API)

This covers the one-time setup on Meta's side. The code is already wired up
and waiting for three values.

## 1. Create the Meta app

1. Go to https://developers.facebook.com/apps and create a new app.
2. Choose the **Business** app type.
3. Once created, add the **WhatsApp** product to the app from the dashboard.

## 2. Get your test credentials (free, no business verification needed yet)

Meta gives every new WhatsApp app a free test phone number and up to 5
verified recipient numbers -- enough to fully build and demo this before
you ever apply for real business verification.

In the app dashboard, under **WhatsApp > API Setup** you'll see:

- **Temporary access token** -- valid for 24 hours, good enough for testing.
  For anything longer-lived, generate a **permanent token** via
  System Users (Business Settings > Users > System Users).
- **Phone number ID** -- NOT the phone number itself, a separate numeric ID
  shown right above/below the test number.

Put these into your backend's `.env`:

```
WHATSAPP_ACCESS_TOKEN=<the token>
WHATSAPP_PHONE_NUMBER_ID=<the phone number id>
WHATSAPP_VERIFY_TOKEN=<make up any string, e.g. agrifora-verify-2026>
```

## 3. Add your own WhatsApp number as a test recipient

Still on the API Setup page: **To** field > **Manage phone number list** >
add your own WhatsApp number > verify it with the code Meta sends you.
Until you go through business verification, Meta will only deliver messages
to numbers you've explicitly added here.

## 4. Expose your local backend to the internet

Meta needs to reach your webhook over a public HTTPS URL -- it can't call
`localhost` or your LAN IP directly. Easiest option while developing:

```
ngrok http 5000
```

This gives you a URL like `https://abcd1234.ngrok-free.app`. Your webhook
URL is that plus `/whatsapp/webhook`, e.g.:

```
https://abcd1234.ngrok-free.app/whatsapp/webhook
```

(ngrok URLs change every time you restart it on the free tier, so you'll
re-do step 5 each session -- that's normal at this stage.)

## 5. Register the webhook with Meta

In the app dashboard: **WhatsApp > Configuration > Webhook** > Edit.

- **Callback URL**: your ngrok URL + `/whatsapp/webhook`
- **Verify token**: whatever you put in `WHATSAPP_VERIFY_TOKEN` above

Click **Verify and save**. Meta will hit your `GET /whatsapp/webhook`
immediately -- if your backend is running, this should succeed right away.

Then click **Manage** next to webhook fields and subscribe to the
**messages** field specifically (this is what actually delivers incoming
texts to your endpoint -- easy to miss).

## 6. Test it

From your own WhatsApp (the number you verified in step 3), message the
test business number shown in the dashboard. You should get the "Welcome
to Agrifora! What's your name?" reply. Reply with your name, then try
`REQUEST` and `STATUS`.

## Going to production later

Free test mode is fine for a pilot/demo, but for real assistants to message
the bot without you manually adding their numbers first, you'll eventually
need:

- **Business verification** (Meta Business Manager, takes a few days)
- A **real WhatsApp Business number** (can't be a number already active on
  regular WhatsApp/Business App)
- **Message templates** approved by Meta for anything sent *outside* the
  24-hour window after an assistant's last message (e.g. if you wanted to
  proactively remind someone who hasn't messaged in a while) -- the current
  match notification works fine as a free-form message because it's sent
  in response to the assistant's own recent activity, but this is worth
  knowing about before you rely on it at scale.
