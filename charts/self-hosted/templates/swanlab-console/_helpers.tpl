{{/*
SwanLab-Console Fullname
Cut of 40 chars to comply with k8s name limit.
*/}}
{{- define "swanlab.console.fullname" -}}
{{- if .Values.console.fullnameOverride -}}
{{- .Values.console.fullnameOverride | trunc 40 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-console" (include "swanlab.fullname" .) | trunc 40 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{/*
SwanLab-Console Image
The Console ships its own version line, so the tag never falls back to the
SwanLab appVersion; an empty tag is a values error, not a broken pull.
*/}}
{{- define "swanlab.console.image" -}}
{{- $tag := .Values.console.image.tag | toString -}}
{{- if empty $tag -}}
  {{- fail "console.image.tag must not be empty: the Console image version is independent of the chart appVersion." -}}
{{- end -}}
{{- printf "%s:%s" .Values.console.image.repository $tag -}}
{{- end -}}

{{/*
SwanLab-Console Selector labels
*/}}
{{- define "swanlab.console.selectorLabels" -}}
{{ include "swanlab.selectorLabels" . }}
app.kubernetes.io/component: {{ include "swanlab.name" . }}-console
{{- end -}}

{{/*
SwanLab-Console Common labels
*/}}
{{- define "swanlab.console.labels" -}}
{{ include "swanlab.console.selectorLabels" . }}
app.kubernetes.io/service: console
{{- if .Values.console.customLabels }}
{{ toYaml .Values.console.customLabels }}
{{- end }}
{{- end -}}

{{/*
SwanLab-Console Deployment / Service annotations (metadata.annotations)
*/}}
{{- define "swanlab.console.annotations" -}}
{{- if .Values.console.customAnnotations }}
{{- toYaml .Values.console.customAnnotations }}
{{- end }}
{{- end -}}

{{/*
SwanLab-Console Pod extra labels (template.metadata.labels)
*/}}
{{- define "swanlab.console.podLabels" -}}
{{- if .Values.console.customPodLabels }}
{{- toYaml .Values.console.customPodLabels }}
{{- end }}
{{- end -}}

{{/*
SwanLab-Console Pod annotations (template.metadata.annotations)
*/}}
{{- define "swanlab.console.podAnnotations" -}}
{{- if .Values.console.customPodAnnotations }}
{{- toYaml .Values.console.customPodAnnotations }}
{{- end }}
{{- end -}}

{{/*
SwanLab-Console Tolerations
*/}}
{{- define "swanlab.console.tolerations" -}}
{{- if .Values.console.customTolerations }}
{{- toYaml .Values.console.customTolerations }}
{{- end }}
{{- end -}}

{{/*
SwanLab-Console NodeSelector
*/}}
{{- define "swanlab.console.nodeSelector" -}}
{{- if .Values.console.customNodeSelector }}
{{- toYaml .Values.console.customNodeSelector }}
{{- end }}
{{- end -}}

{{/*
SwanLab-Console Port
*/}}
{{- define "swanlab.console.port" -}}
{{- 3000 -}}
{{- end -}}

{{/*
SwanLab-Console gateway URL (internal entrypoint of this release).
The Console calls the gateway from inside the cluster and never bypasses it.
*/}}
{{- define "swanlab.console.gatewayUrl" -}}
{{- if .Values.console.gatewayUrl -}}
{{- .Values.console.gatewayUrl -}}
{{- else -}}
{{- include "swanlab.gateway.url" (list (include "swanlab.gateway.fullname" .) .Release.Namespace (include "swanlab.clusterDomain" .) (include "swanlab.gateway.internal" .)) -}}
{{- end -}}
{{- end -}}

{{/*
SwanLab-Console public URL.
Taken from console.publicUrl, or derived from the Ingress host when the Ingress
is enabled. Required: the activation redirect and cookie scope need an absolute
URL, and no sane default exists.
*/}}
{{- define "swanlab.console.publicUrl" -}}
{{- $url := .Values.console.publicUrl | default "" -}}
{{- if not $url -}}
{{- if and .Values.console.ingress.enabled .Values.console.ingress.host -}}
{{- $scheme := "http" -}}
{{- if .Values.console.ingress.tls -}}
{{- $scheme = "https" -}}
{{- end -}}
{{- $url = printf "%s://%s" $scheme .Values.console.ingress.host -}}
{{- else -}}
{{- fail "console.publicUrl is required when console.ingress is disabled or has no host." -}}
{{- end -}}
{{- end -}}
{{- trimSuffix "/" $url -}}
{{- end -}}

{{/*
SwanLab-Console metrics targets (JSON array for CONSOLE_METRICS_TARGETS).
Explicit console.metrics.targets overrides the defaults; otherwise point at this
release's Server, House and Auth Services on their application port.
*/}}
{{- define "swanlab.console.metricsTargets" -}}
{{- $targets := .Values.console.metrics.targets -}}
{{- if not $targets -}}
{{- $targets = list
  (dict "name" "Server" "url" (printf "http://%s:%s/metrics" (include "swanlab.server.fullname" .) (include "swanlab.server.port" .)))
  (dict "name" "House" "url" (printf "http://%s:%s/metrics" (include "swanlab.house.fullname" .) (include "swanlab.house.port" .)))
  (dict "name" "Auth" "url" (printf "http://%s:%s/metrics" (include "swanlab.auth.fullname" .) (include "swanlab.auth.port" .)))
-}}
{{- end -}}
{{- toJson $targets -}}
{{- end -}}

{{/*
SwanLab-Console activation URL
*/}}
{{- define "swanlab.console.activationUrl" -}}
{{- if .Values.console.activationUrl -}}
{{- .Values.console.activationUrl -}}
{{- else -}}
{{- printf "%s/activation" (include "swanlab.console.publicUrl" .) -}}
{{- end -}}
{{- end -}}
