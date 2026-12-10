# Newcomer questions

These are the questions people ask most in their first days with goat, in the order they come up: from the welcome message to the first practice task. The last six sections are for platform operators who connect their goatnet to a partner's goatnet.

Several answers say to ask your goatnet's administrator. That is the person or team that sent your invitation or onboarding files. goat itself cannot tell you who that is for your goatnet; your welcome message can.

## Read the welcome message

### Who can help me get started?

Your goatnet's administrator, the person or team that sent your invitation. You do not need anyone else's name. They can route your request, but only the authority responsible for your goatnet can approve access. See [Still stuck?](troubleshooting.md#still-stuck).

### It says "Developer," but the page I land on has a different name. How can I tell whether it's the right place?

Stop before you use the page and ask your administrator to confirm the environment it shows against your assignment. A familiar name or a link that works does not prove you reached the intended environment.

### I see links for a guide, a portal, and other tools. Which ones do I need just to get started?

For the command-line setup, only this guide: start with [Getting started](getting-started.md). Your administrator tells you which portal and other tools your assignment needs.

### My invitation says the link has expired. Who can send me another one, and what information do they need?

Your administrator. Tell them the environment name from the invitation, roughly when you tried, and the exact error text. Do not forward the invitation link itself.

## Choose where to work

### I have Windows, Ubuntu, and a browser on the same laptop. Which one should I open for this step?

The one where you will run goat. Use the Windows example in PowerShell and the Linux example in Ubuntu; use the browser only for web pages. On a managed device, ask which installation your team supports. See [Quick install](install.md#quick-install).

### The guide says "open a terminal." What does that look like, and how can I tell which terminal I'm in?

A terminal is the window where you type commands. The window or tab title says PowerShell or Ubuntu. Pick the install example for that shell before you paste a command.

### I'm using a remote desktop. Do I install the software there or on the laptop in front of me?

On the machine your team has chosen for goat; ask if you are not sure. The remote desktop and your laptop have separate files and programs, so tell whoever helps you which one you are working in.

### My computer asks for an administrator password. Is that expected, and who can help if I don't have one?

Stop at the prompt and note which install step opened it. The install in this guide puts goat in your own home folder and needs no administrator rights. If your device asks anyway, ask your workstation support whether that is expected on this device.

## Sign in and recognize the account

### The sign-in page asks for a username. Should I use my email, the name in my invitation, or my computer login?

Use the identifier your invitation names. Each goatnet decides this, so if the invitation does not say, ask your administrator.

### The browser signed me in automatically. Where can I see which account it picked?

In the page's account or profile menu, if it has one. If you cannot tell, ask your administrator how to confirm it before you change anything.

### I can sign in, but the page I was told to open says I don't have access. Is my account still being set up?

Possibly. Signing in proves only that your account exists. Send your administrator the page name and the exact message so they can check what your account is allowed to open.

### I closed the setup page halfway through. How do I find out whether to resume or ask for a new invitation?

Ask your administrator. Tell them the last screen you finished and whether you saw an expiry message. Keep recovery links and codes to yourself.

## Connect to the team network

### My internet works. Why can I open ordinary websites but not the team portal?

goat services listen only inside your goatnet's private network, the mesh, so an internet connection alone does not reach them. Run `goat doctor` and look at the first step that fails. See [Reading `goat doctor`](troubleshooting.md#reading-goat-doctor).

### The instructions mention NetBird and a "mesh." What am I connecting to, and what should I see when it works?

The mesh is a private network of encrypted WireGuard tunnels between the devices allowed on your goatnet; NetBird manages it. When it works, the mesh step of `goat doctor` passes. The later steps check the router, your certificate and the portal.

### NetBird says "connected," but the portal still won't open. What should I check next?

Run `goat doctor` and read the first step that fails. A working mesh still leaves the router, your certificate and your portal token to check. Report the failing step and its exact error.

### I already use NetBird for another environment. How do I check which one I'm connected to before changing anything?

Run `goat context show` to see the active goat context, and look at the network the NetBird client shows. Ask your administrator to confirm both are your assigned environment before you switch anything. See [`goat context show`](reference.md#goat-context-show).

## Install and verify the goat command

### The download page offers several files. Which one goes with my computer?

The one for the operating system and processor where goat will run. Windows has one build, `amd64`. In WSL (Windows Subsystem for Linux), use the Linux build that matches your Ubuntu. See [Platforms](install.md#platforms).

### The guide says to verify a checksum. What does that tell me, and what do I do if it doesn't match?

It tells you the file you downloaded is byte for byte the file the download site published. If it does not match, do not run the file: download it again and check again. See [Verify the download](install.md#verify-the-download-recommended).

### I downloaded the file, but typing `goat` gives "command not found." How can I tell whether it installed in this terminal?

In Ubuntu or macOS, check that the file is in `~/.local/bin` and that this folder is on your `PATH`. In PowerShell the guide runs goat by its full path, `& "$env:USERPROFILE\goat.exe"`. Run `goat --version` in the same terminal you will use.

### How can I check which version I'm running before I follow instructions written for a different version?

Run `goat --version`. This guide is served with the binary your goatnet serves, so the two match. Instructions read from the `main` branch of the source repository can describe a newer version. See [Updating](install.md#updating) and [Three names, three uses](https://github.com/USAREUR-AF/goatcore/blob/main/docs/design/community-and-stable-line.md#three-names-three-uses).

## Try the practice environment

### Can I try this before my account or onboarding files arrive?

Yes. Once goat is installed, `goat hello` and `goat tutor` run in a built-in sandbox that needs no bundle and no network. See [Getting started](getting-started.md#1-say-hello).

### How do I make sure my practice message stays on my laptop?

Run `goat hello --sandbox` and check for the `◇ SANDBOX` banner on the first line. The sandbox is simulated inside goat on your laptop. See [Practice without risk](troubleshooting.md#practice-without-risk).

### I saw "round-trip complete," but the first line said "SANDBOX." Am I connected to a real goatnet yet?

No. You completed a simulated round trip. To check a real goatnet, select its profile and run `goat doctor`.

### I stopped halfway through the tutorial. Can I continue where I left off without redoing my setup?

Yes. Run `goat tutor` again; it saves your place. `goat tutor --reset` starts over, so use it only when you want to. See [Take the tour](getting-started.md#2-take-the-tour).

## Verify who issued the onboarding files

### I received a `.pem` file and a `.cbor` file. What is each one for, and which one comes first?

The `-ca.pem` file is the public certificate of the authority that issued your identity. The `.cbor` bundle holds your private key and access token: never send it to anyone, and tell your administrator if it was shared. Run `goat ca add` on the `.pem` first, compare the fingerprint it prints with the one your administrator gave you, and run `goat profile init` on the bundle only if they match. See [Attach a real environment](getting-started.md#3-attach-a-real-environment).

### The screen shows a long string called a fingerprint. Where do I get the one I'm supposed to compare it with?

From your administrator, over a different channel from the one that delivered the files, for example a call. Compare the whole value, not only the start and end.

### The fingerprints differ by one character. What should I do before continuing?

Stop. One different character means a different authority. `goat ca add` has already trusted it, so run `goat ca ls` to find its id and `goat ca rm <id>` to remove it. Do not run `goat profile init`. Send your administrator both full values over the separate channel. See [`goat ca rm`](reference.md#goat-ca-rm).

### I received the bundle but can't find its matching trust file. Who can confirm which file belongs with it?

Your administrator. Ask for the matching `-ca.pem` and its fingerprint over a separate channel. A similar file name is not enough to trust an authority.

## Import the bundle and choose a profile

### What does "import the bundle" mean, and how will I know it worked?

It installs the identity in the bundle as your goat profile: `goat profile init <bundle.cbor>`, after `goat ca add`. Then `goat init` lets you select that environment, and `goat doctor` confirms it works.

### The bundle is in Windows Downloads, but the command in Ubuntu says it can't find the file. How do I check where it is looking?

Ubuntu under WSL has its own home folder. Your Windows drive usually appears under `/mnt/c`, so the file is at a path like `/mnt/c/Users/<you>/Downloads/<bundle>.cbor`. Run `ls` on that folder to confirm the name.

### The wizard shows a sandbox and a real environment. Which should I pick for the task I'm doing today?

The sandbox for practice. The real environment for assigned work, once you have checked its fingerprint and profile. If your assignment is unclear, ask your administrator.

### I already have a profile with a similar name. How do I check which profile is active before using the new one?

Run `goat context show` for the active context and `goat profile show` for the active profile, and compare them with the environment you were assigned. `goat context use <name>` switches. See [`goat profile show`](reference.md#goat-profile-show).

## Check the connection with goat doctor

### The guide says to run `goat doctor`. What exactly should I type, and what does a successful result look like?

Type `goat doctor`. It checks four steps in order: mesh, router, certificate, portal. When all four pass, it shows a small 🐐. See [Reading `goat doctor`](troubleshooting.md#reading-goat-doctor).

### The network check passed, but the router check failed. Which part worked, and what should I report?

You are on the mesh, but goat could not reach the fabric's router. Either the router is down or your profile's endpoint is wrong. Report the router step, your profile name and the exact error to your administrator.

### The router is reachable, but the certificate step failed. Does that tell me anything about my password?

No. The certificate step is about the identity in your profile, not a password. Run `goat profile show` to see its expiry; if it has expired, you need a new bundle from your administrator.

### The first checks passed, but the portal rejected my sign-in token. Who can tell whether it expired or my access changed?

Your administrator. The portal step fails when your token has expired or been revoked, and they can re-onboard you. Send the error, but never the token itself. See [Common situations](troubleshooting.md#common-situations).

## Find the right page and understand access

### The portal opens now. Where do I find the training guide or the task I'm supposed to do first?

`goat tutor` is the self-paced tour in this guide. Some goatnets also run [goat gym](https://github.com/usareur-af/goatstuff/tree/main/ops/gym), a set of training modules. Your administrator tells you which exercise to start with.

### Someone told me to open Panoscope. What is it for, and do I need it to finish my first day?

[Panoscope](https://github.com/usareur-af/goatstuff/tree/main/ops/panoscope) is a live view of the data fabric: peers, topics and messages as they move. Whether you need it on day one depends on your assignment; ask your administrator.

### My teammate sees an item I can't see. How do I tell whether that is expected for my account?

Ask your administrator to check your account's permissions. Access in goat depends on who you are, so two accounts can see different things.

### If I can see a topic or dashboard, how do I find out whether I'm allowed to change or publish anything there?

Seeing a topic does not mean you may publish to it: reading and publishing are separate permissions. Ask your administrator what your assignment allows before you publish. See [Work with topics](everyday.md#work-with-topics).

## Finish a practice task and recognize success

### The exercise says "subscribe." In everyday terms, am I watching something or sending something?

Watching. `goat sub <topic>` shows messages on a topic as they arrive; `goat pub <topic> --payload <payload>` sends one (or pipe the payload on stdin). See [Publish and subscribe](everyday.md#publish-and-subscribe).

### I'm watching a practice topic and nothing appears. How do I tell whether it's waiting for a message or I picked the wrong topic?

A subscription shows nothing until someone publishes. Check the topic name against the exercise, character for character, and check which environment you are in. `goat hello --sandbox` confirms the practice path works.

### What result should I see so I know I completed the exercise, and how do I stop watching when I'm done?

The exercise states what a pass looks like. Ctrl-C stops `goat sub`.

### My practice exercise and connection checks both passed. Is there a separate team step before I can say onboarding is complete?

That depends on your team. Tell your administrator that `goat doctor` passed and the exercise is done; they know whether a sign-off or a further access request follows.

## Get help and return the next day

### I got an error code I don't understand. Is there a way to look up that specific code in plain English?

Yes: `goat explain E_OFF_MESH`, with your code in place of `E_OFF_MESH`. You can also paste the whole error text after `goat explain`. See [Understanding an error code](troubleshooting.md#understanding-an-error-code).

### If I ask for help, which details are useful, and what should I leave out of a screenshot or message?

Send the command, the failing step, the error code and `goat --version`; `--json` gives a complete record of the output. Before you send, remove tokens, private keys, recovery links and anything else personal. See [Still stuck?](troubleshooting.md#still-stuck).

### If the usual onboarding person is away, where is the team's backup contact listed?

Each goatnet sets its own; check your welcome message or ask your goatnet's administrator.

### Everything worked yesterday. After restarting my laptop, what's the quickest way to check where the problem starts?

Check you are in the right context, then run `goat doctor`: the first step that fails is where the problem starts. Often it is the mesh tunnel, which may need to come up again after a restart. `goat status` gives a one-line summary. See [Check you're connected](everyday.md#check-youre-connected).

## Decide who owns the connection

This section and the five after it are about connecting two goatnets that different organizations run, called federation. The procedure is the [federation runbook](https://github.com/USAREUR-AF/goatcore/blob/main/docs/operations/sovereign-federation-runbook.md); [tutorial 3](https://github.com/USAREUR-AF/goatcore/blob/main/docs/tutorials/03-boundary-node.md) walks through it.

### Our two organizations want to connect. Who on each side can approve the connection, and who actually issues the certificates?

Each side runs its own certificate authority (CA) and issues its own certificates. The platform operators of the two goatnets run the procedure. Each organization decides who may approve the connection and what data it releases, and both agree in writing what flows in which direction. See [Before you start](https://github.com/USAREUR-AF/goatcore/blob/main/docs/operations/sovereign-federation-runbook.md#before-you-start).

### I'm onboarding as a developer. Which certificate questions can I answer myself, and which belong to the platform operator or the person responsible for the CA?

You can check your own bundle and compare fingerprints you are given. The peering with a partner, which CAs to trust and issuing certificates belong to your platform operators and CA operators.

### The person who usually confirms certificates is away. How do we verify who is authorized to speak for that partner?

Through the partner's own established contact or delegation process. This guide cannot tell you who may speak for another organization.

### Are we adding another site to our own network or connecting two independently run networks? Why does that change whose certificate we trust?

A new site of your own goatnet shares your identities and your CA. A partner's goatnet keeps its own CA and identities. Its CA belongs only on the edge router you dedicate to that partner, never on your core router: there it could vouch for any name your own services use. See [The words used here](https://github.com/USAREUR-AF/goatcore/blob/main/docs/tutorials/03-boundary-node.md#the-words-used-here).

## Identify the certificate or key being requested

### Someone asked for "your cert." Do they mean my personal login certificate, our goatnet's public CA certificate, or a certificate for the partner connection?

Ask what they need to check. Your goatnet's CA certificate is public. Your `.cbor` bundle holds your private key and token: never send it, and tell your administrator if it was shared. For federation, the CA certificates are exchanged by the procedure itself, through the peering directory; nobody sends them by hand.

### We have a national root CA, an intermediate CA, and the CA named in our goat package. How do I identify the issuer the agreement actually refers to?

It is the CA whose SHA-256 fingerprint equals the package's `identity.ca_fingerprint`. Only that certificate is uploaded for the partner. Your CA operator can confirm which file it is. See [Step 3](https://github.com/USAREUR-AF/goatcore/blob/main/docs/operations/sovereign-federation-runbook.md#step-3--exchange-packages-and-ca-certificates-through-the-directory) of the runbook.

### I see files marked outward, inward, core, and republisher. In plain English, what job does each one do?

They are the four certificates your CA issues for one peering, with names taken from the agreement. Outward is what your edge router shows the partner. Inward is what your edge shows your own core. Core is what your core router shows your edge. Republisher is for the process that puts your released data under the name the partner receives. See [Step 4](https://github.com/USAREUR-AF/goatcore/blob/main/docs/operations/sovereign-federation-runbook.md#step-4--stand-up-your-edge-router).

### The partner asked for a public certificate and a verification key. How do I recognize what can be exchanged and what must stay private?

The public CA certificate and the package's verifying key are exchanged, by the procedure, and read aloud on a call. Every private key stays with its owner: the CA key, the package signing key and the certificate keys. No step of the procedure exchanges a private key; if someone asks for one, the procedure is being done wrong.

## Confirm the partner and the exchange

### Our partner sent a certificate file. What lets me know it really came from the partner we intended to connect to?

Nothing in the file does. The procedure fetches the partner's CA certificate from the peering directory, not from a message; a file handed over directly is used only when a partner can reach no directory. Either way, the check is the call: each side reads its verifying key and CA fingerprint aloud to the other.

### On the verification call, which value do I read out, which value does the partner read back, and who records the result?

Each side reads its own verifying key (11 groups) and CA fingerprint (16 groups) aloud, group count first, and the other reads them back against its own screen. When both match, `goatbuilder federate` records both keys. Through the script instead of the command, you write them to `keys.txt` yourself. See [Confirmation 1](https://github.com/USAREUR-AF/goatcore/blob/main/docs/operations/sovereign-federation-runbook.md#plan--validate-and-explain-the-change).

### The file and the fingerprint came in the same message. What independent check does the runbook expect before either side trusts it?

The read-aloud call with the partner's known operator. A fingerprint that arrives with the file it describes proves nothing, because whoever changed one can change the other.

### The package verification key matches, but one character of the CA fingerprint differs. Which check failed, and who needs to resolve it before we continue?

The CA check failed. Answer no: nothing is recorded or composed. Treat it as a possible interception until both operators have found the cause. A matching key does not make up for a different CA fingerprint.

## Use the agreement and put trust in the right place

### Both CA fingerprints matched, but the number shown for our agreement is different on the two screens. Are we approving the same thing?

No. The agreement digest identifies the exact agreement, so different digests mean different agreements. Do not confirm; run `goatbuilder federate diff` with the other operator to find the difference. See [Step 1](https://github.com/USAREUR-AF/goatcore/blob/main/docs/operations/sovereign-federation-runbook.md#step-1--run-goatbuilder-federate-partner).

### Who decides the name on the peering certificate? Do I type a name we agreed on by email, or does it come from the verified agreement?

From the verified agreement. Both sides derive the names from the two packages, and the partner's access rules match them character for character, which is why nobody types them. See [Step 2](https://github.com/USAREUR-AF/goatcore/blob/main/docs/operations/sovereign-federation-runbook.md#step-2--the-names-and-prefixes-come-from-the-agreement).

### The partner's public CA file is ready. Which part of our system is supposed to trust it, and how can I tell if I'm looking at the wrong place?

Only the edge router dedicated to that partner, on its own host in node class `PEERING-EDGE`. Its setting `goat_zenoh_edge_partner_ca_path` points at that partner's CA and nothing else. If you find the partner's CA on your core router, that is the wrong place, and the most damaging mistake this procedure allows. Your platform operator can show you where your goatnet keeps these settings.

### We already connect to one partner. When a second partner joins, how do I tell which agreement and trust bundle belong to which partner?

Each peering is named after its partner, with its own declaration, edge router and trust bundle. The peering directory currently holds one package per party, so a party's second peering replaces the first one's package; until that changes, stand up one peering per party at a time.

## Tell certificate trust from permission to exchange

### We verified each other's certificates. Does that mean either side can read anything yet?

No. Holding a partner's CA grants nothing. A tunnel, and then one access rule for the agreed data, are separate steps. See [Recognition is not access](https://github.com/USAREUR-AF/goatcore/blob/main/docs/tutorials/03-boundary-node.md#recognition-is-not-access).

### The encrypted connection succeeds, but our agreed test message is refused. Is that enough evidence to request a new certificate?

No. A connection proves only that the partner's certificate chains to the CA you installed. The usual cause is a name that does not exactly match the agreed one. A refusal is not reported to the sender, so read the log of the receiving router. See [If something does not work](https://github.com/USAREUR-AF/goatcore/blob/main/docs/operations/sovereign-federation-runbook.md#if-something-does-not-work).

### My colleague can sign in to our goatnet. Does federation give that person an account on the partner's goatnet too?

No. Each goatnet keeps its own identities, and no account crosses between them.

### Who confirms which data may cross, and what result shows the agreed exchange works while other access is refused?

Both organizations, in writing, before the procedure starts. The proof is phase 14, `goatbuilder federate test`, run on both sides: every required check must read PASS, and a check that is BLOCKED or SKIP is never a pass. With a real partner, both sides run it together with `--bilateral`; that mode has not yet run between two goatnets on real machines. Only after both sides pass and both operators approve is the peering marked `exchanging`, through a reviewed change. See [Done means proven, not deployed](https://github.com/USAREUR-AF/goatcore/blob/main/docs/tutorials/03-boundary-node.md#done-means-proven-not-deployed).

## Diagnose expiry, replacement, and loss of trust

### The error says "expired." Is it my login certificate, a peering component's certificate, the issuing CA, or the agreement that expired?

Read the failing step and the item the error names. For your own login, `goat profile show` shows your certificate's expiry. For a peering, ask your platform operator which certificate or agreement it is before choosing a fix.

### Our partner announced a new CA fingerprint before the old CA expires. How do both sides tell which is current, which comes next, and whether their installed versions support the change?

In package version 2, `identity.ca_fingerprint` is the current CA and `identity.ca_fingerprint_next` the next. The announcement counts only once it is read aloud and read back on a call, and both sides compare the new agreement digest. The overlap works only when both sides use version 2; on version 1 the rotation has a gap, and data stops until both sides have moved. `goatbuilder federate rotate <partner> ca` runs it and is built, not yet measured on a running peering. See [The CA overlap](https://github.com/USAREUR-AF/goatcore/blob/main/docs/design/federation-key-rotation.md#4-the-ca-overlap) and [ADR 1242](https://github.com/USAREUR-AF/goatcore/blob/main/docs/adr/1242-a-partys-next-ca-is-announced-in-package-v2-so-its-ca-rotates-without-a-gap.md).

### One side has moved to the replacement CA. What evidence do both operators need before retiring the old one?

Every certificate the rotating side's hosts present for this peering must be issued by the new CA; `rotate <partner> ca retire` reads them back from the running containers and refuses otherwise. Then both sides confirm a new agreement, each removes the old CA, and phase 14 passes again. From that moment certificates of the old CA are refused.

### Someone reports that the CA's private key might have been exposed. Who handles that incident on each side, and why is an ordinary scheduled renewal the wrong procedure?

Each side's platform operator, each on their own systems. A CA that may be compromised is never kept in an overlap, because staying trusted is what an attacker holding its key wants. If it is the partner's CA, your operator cuts the partner from the tunnel at once, then runs `goatbuilder federate rotate <partner> ca distrust --fingerprint <sha256>`; when that CA is the only one of the partner's the peering trusts, the command also needs `--data-from-partner-stops`, and data from the partner stops until a package naming another CA is confirmed. Or your operator backs the peering out with `goatbuilder federate backout <partner>`. If it is your own CA, your CA operator replaces it at once with `rotate <partner> ca gap --compromised --next-ca <pem>`, and data stops until the partner takes the new package. Federation has no certificate revocation list: cutting the tunnel is the control that works. See [Step 9](https://github.com/USAREUR-AF/goatcore/blob/main/docs/operations/sovereign-federation-runbook.md#step-9--ending-it).
