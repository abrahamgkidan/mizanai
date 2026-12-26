# Install MizanAI

You need one Linux server with 4 vCPU, 16 GB of memory, 50 GB of free disk, Docker Engine 27 or later with Compose,
and OpenSSL 3. The server needs no internet connection. Allow about 30 minutes.

You should have received the bundle (`mizan-0.1.0.tar`, with its `.sha256` and `.sha256.sig` files) and, **separately**,
the public key `mizan.pub.pem`.

> Load no real borrower data until compliance sign-off is in writing (SEC-08).

## Encrypt the disk

MizanAI stores loan data in Docker's data folder (usually `/var/lib/docker`) and in the folder you unpack below. Both, and
any swap space, must be on an encrypted disk before real data is loaded (SEC-06). Use LUKS when the server is set up.
`install.sh` warns when it cannot see such a disk. It cannot see encryption done by the disk itself or by the virtual
machine's host; if you rely on that, have the bank's security team confirm it in writing.

## 1. Check the bundle

Do this before you unpack it. Use the key that reached you separately, never one that came with the bundle.

```
openssl pkeyutl -verify -pubin -inkey mizan.pub.pem -rawin -in mizan-0.1.0.tar.sha256 -sigfile mizan-0.1.0.tar.sha256.sig
sha256sum -c mizan-0.1.0.tar.sha256
```

The first must say *Signature Verified Successfully* and the second *OK*. If either does not, stop and call your
EssetFirst contact.

## 2. Install

```
tar -xf mizan-0.1.0.tar
cd mizan-0.1.0
./install.sh
```

The script loads the images, makes the passwords, keys and certificates in `secrets/`, creates the database and starts
the service. Traffic between MizanAI and its database is encrypted too.
The folder you unpacked is the installation. Keep it. All commands below run inside it.

**Now copy `secrets/` to a safe place away from this server.** Without it no backup can be restored. Backups start by themselves;
read BACKUP.md to send them to another machine.

## 3. Create the first accounts

Each person has their own account. You are asked to type the first password (12 characters or more); the person
changes it after signing in, under their name at the top right.

```
read -rs P; echo "$P" | docker compose run --rm -T tool user create --username admin1 --role admin --password-stdin
read -rs P; echo "$P" | docker compose run --rm -T tool user create --username lead1 --role risk_lead --password-stdin
read -rs P; echo "$P" | docker compose run --rm -T tool user create --username officer1 --role officer --district D01 D02 --password-stdin
```

Roles are `officer`, `risk_lead`, `auditor` and `admin`. An administrator can add the rest on the Users page.

## 4. Prepare a model

Put the lender's five CSV files in `exports/`. To try the system first, use the synthetic data: `cp sample/* exports/`.

```
docker compose run --rm tool validate --data /exports --report /work/validate.json
docker compose run --rm tool train --data /exports --cutoff 2023-12-31 --model /work/model
docker compose run --rm tool backtest --data /exports --from 2024-01-01 --to 2025-03-31 --model /work/model --out /work/backtest.csv
docker compose run --rm tool report --data /exports --backtest /work/backtest.csv --from 2024-01-01 --to 2025-03-31 --data-end 2025-12-31 --out /work/report
```

Results are in `work/`. Open `work/report/report.html`. Training keeps the simple rules when a trained model does not
beat them, or when there are fewer than 50 past problem loans to judge by.

For the sample data, add `--note "Synthetic data. These figures say nothing about accuracy on real loans."` to `report`.

## 5. Approve the model and make the first list

The credit-risk lead reads the report. A model goes live only with their approval.

```
docker compose run --rm tool model register --model /work/model --report /work/report/report.json
```

The lead signs in, opens **Models**, reads the report and approves it at the foot of that page. Then:

```
docker compose run --rm tool import --data /exports
docker compose run --rm tool weekly --as-of 2025-03-31 --weeks 12
```

Open https://127.0.0.1:8000 on the server and sign in as the officer. The browser warns about the certificate, because the
installer made it itself; step 6 replaces it. The weekly list is ready.

## 6. Let other computers in

By default only the server itself can open the page.

1. Ask the bank's IT team for a certificate for the server's name. Put it, with any intermediate certificates after it, in
   `secrets/web_cert`, and its key, without a pass phrase, in `secrets/web_key`. Both are PEM files. Run
   `chmod 444 secrets/web_*`; the folder itself stays closed to others.
2. Create a file named `.env` beside `compose.yaml` with the address to listen on: `MIZAN_LISTEN=0.0.0.0:443`
3. Run `docker compose up -d --force-recreate web`.

Do not teach people to click past a certificate warning. Renew the certificate before it ends, in the same way.
If the bank uses its own gateway, let it connect to MizanAI over HTTPS.

## 7. If the lender's column names differ

Write a mapping file, put it in `exports/mapping.yaml`, set `MIZAN_MAPPING=/exports/mapping.yaml` in `.env`, and add
`--mapping /exports/mapping.yaml` to the commands above.

```yaml
files:   {loans: facilities.csv}
columns: {loans: {loan_id: ACC_NO, sector: SEC_CD}}    # our name: the lender's name
codes:   {loans: {sector: {"01": agriculture}}}        # the lender's code: our word
```

## Upgrade

Take a backup: `docker compose run --rm backup once`, or as the BACKUP.md of your version says. Check the new bundle as in step 1. Unpack the new bundle, copy `secrets/`, `.env`, `exports/`,
`work/` and `backups/` into it, and run
its `install.sh`. It adds any secret that is new in this version, so copy `secrets/` to your safe place again. The database is kept.
From the first R1 version: the address now starts with `https://`, `MIZAN_HTTPS` in `.env` is no longer needed, and a
gateway must connect over HTTPS. Then note the first audit seal (OPERATE.md). Scores and decisions are never rewritten by an upgrade.
