# Optional paid deploy: one EC2 instance with AWS KMS

> The free route is in [README.md](README.md). Use this only if you want the
> live demo always online with AWS KMS signing (about $1.25/day).

> Research demo. Not for clinical use. Public CT-GAN scans only.

This runs Orthanc, the sealer, the integrity API, a one-shot demo loader and
Caddy (HTTPS) on a single EC2 instance with Docker Compose.

```
internet ──443──> Caddy ──> api:8000 ──> orthanc:8042 (private)
                               │   └──> /data ledger (volume) <── sealer ──> orthanc
                               └──> AWS KMS / Bedrock via the instance IAM role
```

- Only ports 80 and 443 are open to the internet. Orthanc, the API port and
  the sealer stay on the private compose network. The Orthanc UI is reachable
  only through an SSH tunnel.
- There are no AWS access keys on the server. Containers get credentials from
  the instance's IAM role, which can only call `kms:Sign`, `kms:Verify` and
  `kms:GetPublicKey` on the one key, and `bedrock:InvokeModel` on one model.
- Caddy accepts only GET, HEAD and OPTIONS requests. The API is read-only.

Commands below use the AWS CLI from your laptop. Set these first:

```bash
export AWS_REGION=us-east-1
export ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
export KMS_KEY_ID=<your KMS key id>          # ECC_NIST_P256, SIGN_VERIFY
export MY_IP=$(curl -s https://checkip.amazonaws.com)/32
```

## 1. IAM role for the instance

Fill in `deploy/iam-policy.json`: replace `REGION`, `ACCOUNT_ID` and `KEY_ID`,
and replace `MODEL_ID` or `INFERENCE_PROFILE_ID` with the Bedrock model you
enabled. Delete the line you don't use.

```bash
cat > /tmp/ec2-trust.json <<'EOF'
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}
EOF
aws iam create-role --role-name phantomscan-demo --assume-role-policy-document file:///tmp/ec2-trust.json
aws iam put-role-policy --role-name phantomscan-demo --policy-name phantomscan-kms-bedrock \
  --policy-document file://deploy/iam-policy.json
aws iam create-instance-profile --instance-profile-name phantomscan-demo
aws iam add-role-to-instance-profile --instance-profile-name phantomscan-demo --role-name phantomscan-demo
```

## 2. Security group and instance

```bash
VPC_ID=$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)
SG_ID=$(aws ec2 create-security-group --group-name phantomscan-demo \
  --description "PhantomScan demo: HTTPS + SSH from my IP" --vpc-id $VPC_ID --query GroupId --output text)
aws ec2 authorize-security-group-ingress --group-id $SG_ID --protocol tcp --port 80  --cidr 0.0.0.0/0
aws ec2 authorize-security-group-ingress --group-id $SG_ID --protocol tcp --port 443 --cidr 0.0.0.0/0
aws ec2 authorize-security-group-ingress --group-id $SG_ID --protocol tcp --port 22  --cidr $MY_IP

aws ec2 create-key-pair --key-name phantomscan-demo --query KeyMaterial --output text > ~/.ssh/phantomscan-demo.pem
chmod 600 ~/.ssh/phantomscan-demo.pem

AMI=$(aws ssm get-parameter --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64 \
  --query Parameter.Value --output text)
# Hop limit 2 lets containers (one network hop further) reach the instance role.
aws ec2 run-instances --image-id $AMI --instance-type t3.medium --key-name phantomscan-demo \
  --security-group-ids $SG_ID --iam-instance-profile Name=phantomscan-demo \
  --metadata-options HttpTokens=required,HttpPutResponseHopLimit=2,HttpEndpoint=enabled \
  --block-device-mappings 'DeviceName=/dev/xvda,Ebs={VolumeSize=30,VolumeType=gp3}' \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=phantomscan-demo}]'
```

Get the public IP, then build the domain. [sslip.io](https://sslip.io) needs no
signup: IP `3.90.12.34` becomes `3-90-12-34.sslip.io`.

```bash
IP=$(aws ec2 describe-instances --filters Name=tag:Name,Values=phantomscan-demo Name=instance-state-name,Values=running \
  --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)
echo "API_DOMAIN=${IP//./-}.sslip.io"
```

## 3. Install Docker on the instance

```bash
ssh -i ~/.ssh/phantomscan-demo.pem ec2-user@$IP
```

On the instance:

```bash
sudo dnf install -y docker git
sudo systemctl enable --now docker
sudo usermod -aG docker ec2-user
sudo mkdir -p /usr/local/lib/docker/cli-plugins
sudo curl -sSL "https://github.com/docker/compose/releases/download/v2.29.7/docker-compose-linux-$(uname -m)" \
  -o /usr/local/lib/docker/cli-plugins/docker-compose
sudo chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
exit   # log back in so the docker group applies
```

## 4. Code, demo scans and .env

```bash
ssh -i ~/.ssh/phantomscan-demo.pem ec2-user@$IP 'git clone https://github.com/anshikabindlish/PhantomScan.git'
# From your laptop: copy only the three demo scans (public CT-GAN data).
ssh -i ~/.ssh/phantomscan-demo.pem ec2-user@$IP 'mkdir -p PhantomScan/data/ctgan/scans/exp1'
rsync -av -e "ssh -i ~/.ssh/phantomscan-demo.pem" --relative \
  data/ctgan/scans/exp1/./1356 data/ctgan/scans/exp1/./4142 data/ctgan/scans/exp1/./1779 \
  ec2-user@$IP:PhantomScan/data/ctgan/scans/exp1/
```

On the instance, in `~/PhantomScan`, create `.env`. It is gitignored. Do not put
AWS keys in it.

```bash
cat > .env <<'EOF'
ORTHANC_USERNAME=phantomscan
ORTHANC_PASSWORD=<long random string>
PROVENANCE_SIGNER=kms
PROVENANCE_KMS_KEY_ID=<your KMS key id or ARN>
PROVENANCE_AWS_REGION=us-east-1
API_DOMAIN=<ip-with-dashes>.sslip.io
FRONTEND_PROD_URL=https://<neel's app>.vercel.app
BEDROCK_MODEL_ID=<model id or inference profile id; leave empty for the template report>
ML_AI_MODE=off
EOF
chmod 600 .env
```

## 5. Start

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file .env up -d --build
docker compose -f deploy/docker-compose.prod.yml --env-file .env logs -f demo-loader
```

The loader sends the 3 scans, waits for the sealer and analyses each one. It ends
by printing every scan's id and status (first run: a few minutes). Then:

```bash
curl https://$API_DOMAIN/scans
```

Send Neel `https://<API_DOMAIN>` for `NEXT_PUBLIC_API_URL`. If his Vercel URL
changes, update `FRONTEND_PROD_URL` and run `up -d api` again for CORS.

## Demo: tamper a slice

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file .env exec api \
  python /app/scripts/tamper_slice.py <scan id> 42
curl https://$API_DOMAIN/scans/<scan id>/integrity   # signed_tampered, slice 42
```

To reset after recording, delete the volumes and start again. This wipes Orthanc
and the ledger:

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file .env down -v
docker compose -f deploy/docker-compose.prod.yml --env-file .env up -d
```

## Check before submitting

- Open `https://<API_DOMAIN>/scans` in a private window.
- `sudo reboot`, wait 2 minutes, then check again. Every service has
  `restart: unless-stopped`, and the ledger, Orthanc data and analysis cache
  are on volumes, so scans and seals survive a restart.
- `docker compose ... logs sealer` shows one "sealed slice" line per slice and
  no repeated errors.

## Cost (us-east-1, on-demand, approximate)

| Item | Monthly | Per day |
|---|---|---|
| EC2 t3.medium (2 vCPU, 4 GB) | ~$30 | ~$1.00 |
| Public IPv4 address | ~$3.65 | ~$0.12 |
| EBS gp3 30 GB | ~$2.40 | ~$0.08 |
| KMS key (+ a few thousand sign/verify calls) | ~$1 | ~$0.03 |
| Bedrock reports (cached per finding set) | < $1 | cents |
| **Total** | **~$38** | **~$1.25** |

A t3.small (2 GB) costs half as much, but analysing a full CT-GAN scan can need
more than 2 GB of RAM. Stop or terminate the instance after judging. Your $20
budget alert covers about two weeks of this setup.
