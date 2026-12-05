{{- define "orbital.fullname" -}}
{{- printf "%s" .Release.Name | trunc 50 | trimSuffix "-" -}}
{{- end -}}

{{- define "orbital.labels" -}}
app.kubernetes.io/name: orbital
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "orbital.controlPlaneName" -}}
{{ include "orbital.fullname" . }}-control-plane
{{- end -}}

{{- define "orbital.consoleName" -}}
{{ include "orbital.fullname" . }}-console
{{- end -}}

{{- define "orbital.pythonVersionsJson" -}}
{{- $d := dict -}}
{{- range .Values.baseImages.pythonVersions -}}
{{- $_ := set $d . (printf "streamlit-base:py%s" .) -}}
{{- end -}}
{{- $d | toJson -}}
{{- end -}}

{{- /*
builds.systemPackages (issue #362), checked at render time as the control
plane checks them at startup (orbital.config: DEBIAN_PACKAGE_RE, APT_URL_RE):
the names reach the build's Dockerfile and apt-get's command line.
*/ -}}
{{- define "orbital.systemPackagesJson" -}}
{{- $sp := .Values.builds.systemPackages -}}
{{- range $sp.allowed -}}
{{- if not (regexMatch "^[a-z0-9][a-z0-9+.-]+$" (toString .)) -}}
{{- fail (printf "builds.systemPackages.allowed: %q is not a Debian package name (lower-case letters, digits, '+', '-' and '.', at least two characters, starting with a letter or digit)" (toString .)) -}}
{{- end -}}
{{- end -}}
{{- range $key := list "aptProxy" "aptMirror" -}}
{{- $url := toString (get $sp $key) -}}
{{- if and $url (not (regexMatch "^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~%+-]+)*/?$" $url)) -}}
{{- fail (printf "builds.systemPackages.%s must be an http:// or https:// URL (host, optional port and path; no credentials, query or fragment)" $key) -}}
{{- end -}}
{{- end -}}
{{- $sp.allowed | toJson -}}
{{- end -}}

{{- /*
An image reference from the values (issue #395), checked at render time as
the control plane checks its own (orbital.config: IMAGE_REF_RE): it reaches a
Dockerfile's FROM and a build's command line. (list "<values key>" <value>)
*/ -}}
{{- define "orbital.imageRef" -}}
{{- $key := index . 0 -}}
{{- $ref := toString (index . 1) -}}
{{- if not (regexMatch "^[A-Za-z0-9][A-Za-z0-9._/:-]*(@sha256:[0-9a-f]{64})?$" $ref) -}}
{{- fail (printf "%s: %q is not an image reference (e.g. registry.example.com/team/image:tag, optionally @sha256:<digest>)" $key $ref) -}}
{{- end -}}
{{- $ref -}}
{{- end -}}

{{- define "orbital.authSecretName" -}}
{{- if .Values.auth.console.existingSecret -}}
{{ .Values.auth.console.existingSecret }}
{{- else -}}
{{ include "orbital.fullname" . }}-auth
{{- end -}}
{{- end -}}

{{- define "orbital.secretsEncryptionSecretName" -}}
{{- if .Values.secrets.existingSecret -}}
{{ .Values.secrets.existingSecret }}
{{- else -}}
{{ include "orbital.fullname" . }}-secrets-encryption
{{- end -}}
{{- end -}}

{{- define "orbital.registryTlsSecretName" -}}
{{- if .Values.registry.tls.existingSecret -}}
{{ .Values.registry.tls.existingSecret }}
{{- else -}}
{{ include "orbital.fullname" . }}-registry-tls
{{- end -}}
{{- end -}}

{{- define "orbital.registryAuthEnabled" -}}
{{- if and .Values.registry.internal.enabled .Values.registry.internal.auth.enabled -}}true{{- end -}}
{{- end -}}

{{- define "orbital.registryAuthSecretName" -}}
{{ include "orbital.fullname" . }}-registry-auth
{{- end -}}

{{- define "orbital.registryServiceFQDN" -}}
{{ include "orbital.fullname" . }}-registry.{{ .Release.Namespace }}.svc.cluster.local
{{- end -}}

{{/*
After a base-image buildctl run with --metadata-file /tmp/metadata.json: the
digest it pushed, as the container's termination message. Builds use the
base image by that digest (src/orbital/k8s/digests.py).
*/}}
{{- define "orbital.reportDigest" -}}
digest=$(grep -o '"containerimage.digest": *"sha256:[0-9a-f]*"' /tmp/metadata.json | grep -o 'sha256:[0-9a-f]*' || true)
[ -n "$digest" ] || { echo "BuildKit reported no image digest"; exit 1; }
printf '%s' "$digest" > /dev/termination-log
echo "pushed $digest"
{{- end }}

{{/*
Trusted CA certificates (issue #386, docs/ADMIN.md "Trusted CA certificates"):
the ConfigMap holding them (the chart's own, from trustedCA.certificates, or
trustedCA.existingConfigMap), its key, and their PEM text for the
post-install base-image builds (a lookup for an existing ConfigMap).
*/}}
{{- define "orbital.trustedCAEnabled" -}}
{{- if and .Values.trustedCA.certificates .Values.trustedCA.existingConfigMap -}}
{{- fail "trustedCA: set certificates or existingConfigMap, not both" -}}
{{- end -}}
{{- if or .Values.trustedCA.certificates .Values.trustedCA.existingConfigMap -}}true{{- end -}}
{{- end -}}

{{- define "orbital.trustedCAConfigMapName" -}}
{{- if .Values.trustedCA.existingConfigMap -}}
{{ .Values.trustedCA.existingConfigMap }}
{{- else -}}
{{ include "orbital.fullname" . }}-trusted-ca
{{- end -}}
{{- end -}}

{{- define "orbital.trustedCAKey" -}}
{{- if .Values.trustedCA.existingConfigMap -}}{{ .Values.trustedCA.key }}{{- else -}}ca.crt{{- end -}}
{{- end -}}

{{- define "orbital.trustedCAPem" -}}
{{- if .Values.trustedCA.certificates -}}
{{ .Values.trustedCA.certificates }}
{{- else if .Values.trustedCA.existingConfigMap -}}
{{- $cm := lookup "v1" "ConfigMap" .Release.Namespace .Values.trustedCA.existingConfigMap -}}
{{- $pem := "" -}}
{{- if $cm -}}{{- $pem = index ($cm.data | default dict) .Values.trustedCA.key | default "" -}}{{- end -}}
{{- if not $pem -}}
{{- fail (printf "trustedCA.existingConfigMap: ConfigMap %s/%s with key %s not found, and the base-image builds (baseImages.build, baseImages.buildStatic) need its certificates at render time (Helm lookup; `helm template` can't look anything up). Create it before installing, use trustedCA.certificates, or set baseImages.build=false and baseImages.buildStatic=false to build the base images out-of-band." .Release.Namespace .Values.trustedCA.existingConfigMap .Values.trustedCA.key) -}}
{{- end -}}
{{ $pem }}
{{- end -}}
{{- end -}}
