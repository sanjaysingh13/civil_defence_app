# Migrating Django Media Files to AWS S3

The application currently stores uploaded files under:

`civil_defence_app/media/`

Django stores only each file's relative path in PostgreSQL. Preserve the directory structure when uploading the files to S3, and the existing database references will continue to work.

## Existing path mapping

| Local file | S3 object key |
| --- | --- |
| `civil_defence_app/media/1_Abdul Aziz_SDJ.pdf` | `media/1_Abdul Aziz_SDJ.pdf` |
| `civil_defence_app/media/incident_media/66/WhatsApp_Image_2026-07-02_at_11.30.16_AM_2.jpeg` | `media/incident_media/66/WhatsApp_Image_2026-07-02_at_11.30.16_AM_2.jpeg` |
| `civil_defence_app/media/equipment/types/Air_Compressure_Machine.jpeg` | `media/equipment/types/Air_Compressure_Machine.jpeg` |

The database values do not need to change:

- `IncidentMedia.file` stores paths such as `incident_media/66/example.jpeg`.
- `Equipment.picture` stores paths such as `equipment/types/example.jpeg`.
- `documents_ref` stores paths such as `1_Abdul Aziz_SDJ.pdf`.

## 1. Prepare AWS

1. Create an S3 bucket in the same AWS region as the EC2 instance.
2. Enable S3 versioning so accidentally overwritten or deleted files can be recovered.
3. Keep S3 Block Public Access enabled when using private media.
4. Attach an IAM role to the EC2 instance that can read and write the required bucket prefixes.
5. Prefer the EC2 IAM role over permanent AWS access keys stored in `.env`.

The current `config/settings/production.py` requires `DJANGO_AWS_ACCESS_KEY_ID` and `DJANGO_AWS_SECRET_ACCESS_KEY`. Adjust those settings to permit credentials supplied by the EC2 IAM role before deploying.

## 2. Preview the upload

Run this command from the repository root. `--dryrun` shows what would be uploaded without modifying S3. Replace `YOUR_BUCKET_NAME` with the real bucket name.

```bash
aws s3 sync \
  "civil_defence_app/media/" \
  "s3://YOUR_BUCKET_NAME/media/" \
  --dryrun
```

Confirm that the destination keys begin with `media/`, followed by the existing relative paths.

## 3. Upload the media

This command uploads the complete media directory while retaining filenames and nested directories. Quoting the paths ensures that filenames containing spaces are handled correctly.

```bash
aws s3 sync \
  "civil_defence_app/media/" \
  "s3://YOUR_BUCKET_NAME/media/"
```

Do not add `--delete` during the initial migration. That option could remove objects already present in the destination but absent locally.

## 4. Configure production

Set the production environment to use the existing S3 storage configuration:

```dotenv
DJANGO_USE_AWS_STORAGE=True
DJANGO_AWS_STORAGE_BUCKET_NAME=YOUR_BUCKET_NAME
DJANGO_AWS_S3_REGION_NAME=YOUR_AWS_REGION
```

When using an EC2 IAM role, Django and `boto3` should obtain temporary credentials automatically from the instance metadata service. Permanent access keys should not be required.

## 5. Choose public or private media

Personnel documents and incident photographs may contain sensitive information. A private S3 bucket with signed, expiring URLs is therefore recommended.

The current setting is:

```python
AWS_QUERYSTRING_AUTH = False
```

That setting generates unsigned URLs and assumes the objects are publicly readable. With S3 Block Public Access enabled, these URLs will return `403 Access Denied`.

For private media, enable signed URLs:

```python
AWS_QUERYSTRING_AUTH = True
```

If public media is intentionally required, retain unsigned URLs and configure an appropriate bucket or CloudFront policy. Do not make personnel documents public unintentionally.

## 6. Optional custom media domain

To use a stable URL such as `https://media.civildefencewb.org/media/...`:

1. Put CloudFront in front of the private S3 bucket.
2. Configure CloudFront Origin Access Control.
3. Add the media hostname in Cloudflare DNS.
4. Set the custom domain in the production environment.

The custom-domain environment variable is:

```dotenv
DJANGO_AWS_S3_CUSTOM_DOMAIN=media.civildefencewb.org
```

Without a custom domain, Django generates URLs using the bucket's S3 hostname.

## 7. Cutover procedure

1. Keep the existing local site operational.
2. Perform the first S3 sync.
3. Verify several objects directly in S3.
4. Put the local application into maintenance or read-only mode so no files are uploaded during the final cutover.
5. Run the same S3 sync again to copy files added since the first sync.
6. Perform the final PostgreSQL synchronization.
7. Start Django on EC2 with S3 storage enabled.
8. Test incident images, incident videos, equipment pictures, and personnel PDFs.
9. Change the Cloudflare DNS records to direct traffic to the EC2 deployment.
10. Retain the original local media directory as a backup until the migration has been fully verified.

## 8. Verification

After starting the EC2 deployment, open records covering each storage path:

- An incident with an image.
- An incident with a video, if available.
- An equipment type with a picture.
- A volunteer record with a PDF document.

Django should generate the new S3 or custom-domain URL dynamically. Spaces in filenames will be URL-encoded, for example `Abdul%20Aziz`, without requiring a database update.

If a file returns `404`, check whether its S3 object key exactly matches the database value beneath the `media/` prefix. If it returns `403`, check the bucket policy, IAM permissions, and whether signed URLs are enabled.

## 9. Rollback

If verification fails:

1. Restore Cloudflare DNS to the local deployment.
2. Keep the local media directory unchanged.
3. Correct the S3 configuration or object paths.
4. Repeat the final sync and verification before attempting another cutover.

