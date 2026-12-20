{{- define "prism.name" -}}
prism
{{- end -}}

{{- define "prism.fullname" -}}
{{ .Release.Name }}-{{ include "prism.name" . }}
{{- end -}}

{{- define "prism.labels" -}}
app.kubernetes.io/name: {{ include "prism.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "prism.selectorLabels" -}}
app.kubernetes.io/name: {{ include "prism.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}
