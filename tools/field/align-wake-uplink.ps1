param(
    [Parameter(Mandatory)][object[]]$Timeline,
    [Parameter(Mandatory)][AllowEmptyCollection()][object[]]$Events
)
$ErrorActionPreference = 'Stop'
$bySequence = @{}
foreach ($row in $Timeline) {
    $sequence = [long]$row.seq
    if ($bySequence.ContainsKey($sequence)) { throw "Duplicate uplink sequence $sequence" }
    if ($row.admission -eq 'Admitted') { $bySequence[$sequence] = $row }
}
foreach ($event in $Events) {
    $spans = foreach ($span in $event.provenance.spans) {
        $transport = $span.provenance.transport
        if (!$transport) { continue }
        $row = $bySequence[[long]$transport.inbound_seq]
        if ($row) {
            [pscustomobject]@{ sample = [long]$row.sample + [long]$span.offset_samples;
                samples = $span.samples; speech = $span.speech; inbound_seq = $transport.inbound_seq;
                generation = $transport.generation }
        }
    }
    $prior = $null
    if ($event.ts) {
        foreach ($row in $Timeline) {
            if ([long]$row.ts_ms -gt [long]$event.ts) { break }
            $prior = $row
        }
    }
    [pscustomobject]@{ core_seq = $event.seq; kind = $event.kind;
        confirmed_audio_spans = @($spans);
        preceding_uplink_sample = if ($prior) { [long]$prior.sample };
        preceding_uplink_delta_ms = if ($prior) { [long]$event.ts - [long]$prior.ts_ms }
    }
}
