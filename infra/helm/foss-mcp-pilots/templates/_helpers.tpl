{{- define "foss-mcp-pilots.fullname" -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "foss-mcp-pilots.labels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{- define "foss-mcp-pilots.selectorLabels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

# The gateway Deployment and Service select on the component too, so a Service never routes to a
# pilot pod and a pilot's own Service never routes to the gateway pod.
{{- define "foss-mcp-pilots.gatewaySelectorLabels" -}}
{{- include "foss-mcp-pilots.selectorLabels" . }}
app.kubernetes.io/component: gateway
{{- end }}

{{- define "foss-mcp-pilots.pilotSelectorLabels" -}}
{{- include "foss-mcp-pilots.selectorLabels" . }}
app.kubernetes.io/component: pilot
{{- end }}

# The exact name render.py's own service_name() computes for the same pilot (deliberately a
# single DNS label with no release/chart prefix and no dots): mcp-<family>-<platform>. Called as
# `include "foss-mcp-pilots.pilotName" $p` where $p carries `.family`/`.platform`.
{{- define "foss-mcp-pilots.pilotName" -}}
{{- printf "mcp-%s-%s" .family .platform }}
{{- end }}

{{- define "foss-mcp-pilots.gatewayName" -}}
{{- printf "%s-gateway" (include "foss-mcp-pilots.fullname" .) | trunc 63 | trimSuffix "-" }}
{{- end }}
