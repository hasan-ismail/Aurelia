<#
.SYNOPSIS
    Writes spoken test clips with Windows' built-in offline text-to-speech, so the pipeline can be
    tested end to end without a microphone. Each clip gets a .txt file with the exact words spoken.

.EXAMPLE
    .\tools\make_test_audio.ps1                 # writes to C:\npu\testaudio
    .\tools\make_test_audio.ps1 -OutDir D:\clips
#>
[CmdletBinding()]
param([string]$OutDir = 'C:\npu\testaudio')

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
New-Item -ItemType Directory -Force $OutDir | Out-Null

$clips = [ordered]@{
    'test' = 'The quick brown fox jumps over the lazy dog. Then it runs back home before the rain starts.'
    'dictation' = ('I am writing this note to test live dictation on the neural processing unit. ' +
        'The words should appear in the document a moment after I say them, and nothing should be erased. ' +
        'When I pause for a second, the sentence should finish cleanly. ' +
        'Next, I will talk about the weather. Today is sunny with a light breeze, and tomorrow may bring some clouds. ' +
        'Finally, please remember to buy milk, eggs, and bread on the way home.')
    'long' = ('Good morning everyone, and welcome to the weekly project update. ' +
        'This week we finished the first version of the speech recognition pipeline. ' +
        'It runs entirely on the laptop, so no audio ever leaves the machine. ' +
        'The model listens continuously while dictation is on, and it types each word only once it is confident the word will not change. ' +
        'We measured the delay between speaking and typing, and it is usually a little over one second. ' +
        'There are still a few rough edges. Very short phrases are sometimes ignored, and background music can confuse the voice detector. ' +
        'Next week we plan to test it with Google Docs, Notepad, and a few chat applications. ' +
        'We also want to compare the base model with the small model, to see whether the extra accuracy is worth the extra time. ' +
        'If you have questions, please send them to the team before Friday. ' +
        'Thank you for listening, and have a great rest of your week.')
}

$format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
foreach ($name in $clips.Keys) {
    $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
    try {
        $synth.Rate = 0
        $wav = Join-Path $OutDir "$name.wav"
        $synth.SetOutputToWaveFile($wav, $format)
        $synth.Speak($clips[$name])
        $synth.SetOutputToNull()
        $clips[$name] | Out-File -Encoding utf8 (Join-Path $OutDir "$name.txt")
        Write-Host ('{0,-10} {1,8:N0} KB  voice: {2}' -f $name, ((Get-Item $wav).Length / 1KB), $synth.Voice.Name)
    } finally {
        $synth.Dispose()
    }
}
