import { useEffect, useRef } from 'react';
import { api } from '../api';
import { exportWAV } from '../utils/audio';

interface VoiceInputOptions {
  isRecording: boolean;
  isTranscribing: boolean;
  setIsRecording: (value: boolean) => void;
  setIsTranscribing: (value: boolean) => void;
  /** Append the final transcript to the composer. */
  onTranscript: (text: string) => void;
  onError: (message: string) => void;
}

/**
 * Local speech-to-text capture for the composer.
 *
 * Raw PCM is captured through Web Audio (portable across Chromium and
 * WebKitGTK, unlike MediaRecorder codecs), converted to WAV and posted to
 * `/voice/transcribe`. The microphone is released on unmount.
 */
export function useVoiceInput({
  isRecording,
  isTranscribing,
  setIsRecording,
  setIsTranscribing,
  onTranscript,
  onError,
}: VoiceInputOptions) {
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const sourceNodeRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const pcmRef = useRef<Float32Array[]>([]);
  const levelRef = useRef(0);

  const stopMediaTracks = () => {
    mediaStreamRef.current?.getTracks().forEach((track) => track.stop());
    mediaStreamRef.current = null;
  };

  const transcribePcm = async (samples: Float32Array, sampleRate: number) => {
    setIsTranscribing(true);
    try {
      const wav = exportWAV(samples, sampleRate);
      const response = await api.voice.transcribe(wav);
      const text = (response.text || '').trim();
      if (text) {
        onTranscript(text);
      } else if (response.error) {
        onError(response.error);
      }
    } catch (error) {
      onError(`Transcription failed: ${error instanceof Error ? error.message : String(error)}`);
    }
    setIsTranscribing(false);
  };

  const startRecording = async () => {
    if (isRecording || isTranscribing) return;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaStreamRef.current = stream;
      const ctx = new AudioContext();
      audioCtxRef.current = ctx;
      const source = ctx.createMediaStreamSource(stream);
      sourceNodeRef.current = source;
      const processor = ctx.createScriptProcessor(4096, 1, 1);
      processorRef.current = processor;
      pcmRef.current = [];
      processor.onaudioprocess = (event) => {
        const channel = event.inputBuffer.getChannelData(0);
        pcmRef.current.push(new Float32Array(channel));
        let sum = 0;
        for (let i = 0; i < channel.length; i++) sum += channel[i] * channel[i];
        const rms = Math.sqrt(sum / channel.length);
        levelRef.current = Math.min(1, rms * 6);
      };
      // A muted gain node keeps the processor running without playing the mic.
      const silent = ctx.createGain();
      silent.gain.value = 0;
      source.connect(processor);
      processor.connect(silent);
      silent.connect(ctx.destination);
      setIsRecording(true);
    } catch (error) {
      stopMediaTracks();
      levelRef.current = 0;
      onError(`Microphone unavailable: ${error instanceof Error ? error.message : String(error)}`);
    }
  };

  const stopRecording = async () => {
    if (!isRecording) return;
    setIsRecording(false);
    levelRef.current = 0;
    const ctx = audioCtxRef.current;
    const sampleRate = ctx?.sampleRate || 44100;
    try {
      processorRef.current?.disconnect();
    } catch {
      // ignore
    }
    try {
      sourceNodeRef.current?.disconnect();
    } catch {
      // ignore
    }
    stopMediaTracks();
    const chunks = pcmRef.current;
    pcmRef.current = [];
    processorRef.current = null;
    sourceNodeRef.current = null;
    audioCtxRef.current = null;
    if (ctx) {
      try {
        await ctx.close();
      } catch {
        // ignore
      }
    }
    const total = chunks.reduce((count, chunk) => count + chunk.length, 0);
    if (total === 0) return;
    const merged = new Float32Array(total);
    let offset = 0;
    for (const chunk of chunks) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }
    await transcribePcm(merged, sampleRate);
  };

  useEffect(() => {
    return () => {
      if (!mediaStreamRef.current && !audioCtxRef.current) return;
      try {
        processorRef.current?.disconnect();
        sourceNodeRef.current?.disconnect();
      } catch {
        // ignore
      }
      mediaStreamRef.current?.getTracks().forEach((track) => track.stop());
      mediaStreamRef.current = null;
      void audioCtxRef.current?.close().catch(() => {});
      audioCtxRef.current = null;
      processorRef.current = null;
      sourceNodeRef.current = null;
      pcmRef.current = [];
      levelRef.current = 0;
      setIsRecording(false);
    };
  }, [setIsRecording]);

  return { levelRef, startRecording, stopRecording };
}
