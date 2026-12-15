import { motion } from 'framer-motion';
import { Download, Music, Sparkles, Waves } from 'lucide-react';
import React, { useState } from 'react';
import { toast } from 'sonner';

import { authedPost } from '../services/authedPost';

const LyriaStudio = () => {
  const [prompt, setPrompt] = useState('');
  const [genre, setGenre] = useState('ambient');
  const [isGenerating, setIsGenerating] = useState(false);
  const [generatedAudio, setGeneratedAudio] = useState(null);
  const [isPlaying, setIsPlaying] = useState(false);

  const handleGenerate = async () => {
    if (!prompt.trim()) return;
    setIsGenerating(true);

    try {
      const data = await authedPost('/api/v1/music/generate', { prompt, genre, duration: 45 });
      setGeneratedAudio(data.track.url);
      toast.success('Lyria 4: High-fidelity composition ready');
    } catch (error) {
      toast.error(`Music generation failed: ${error.message}`);
    } finally {
      setIsGenerating(false);
    }
  };

  return (
    <div className="max-w-6xl mx-auto space-y-8">
      {/* Header */}
      <div>
        <h1 className="text-4xl font-bold premium-gradient">Lyria 4 Studio</h1>
        <p className="text-slate-400 mt-2">SOTA Composition • High-Fidelity Audio • Genre Mastery</p>
      </div>

      <div className="grid lg:grid-cols-2 gap-8">
        {/* Controls */}
        <div className="space-y-6">
          <div className="glass-panel p-6 space-y-6">
            <div className="space-y-2">
              <label className="text-sm font-medium text-slate-300 flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-purple-400" />
                Musical Concept
              </label>
              <textarea
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                placeholder="Lofi beats with a melancholic piano melody and rainy atmosphere..."
                className="glass-input w-full min-h-[120px] resize-none"
              />
            </div>

            <div className="space-y-2">
              <label className="text-sm font-medium text-slate-300 flex items-center gap-2">
                <Music className="w-4 h-4 text-indigo-400" />
                Genre Preset
              </label>
              <select value={genre} onChange={(e) => setGenre(e.target.value)} className="glass-input w-full">
                <option value="ambient">Ambient / Atmospheric</option>
                <option value="lofi">Lofi / Chill</option>
                <option value="cinematic">Cinematic Orchestral</option>
                <option value="synthwave">80s Synthwave</option>
                <option value="techno">Industrial Techno</option>
              </select>
            </div>

            <button
              type="button"
              onClick={handleGenerate}
              disabled={isGenerating || !prompt}
              className="glass-button-primary w-full py-4 flex items-center justify-center gap-3"
            >
              {isGenerating ? (
                <>
                  <div className="w-5 h-5 border-2 border-white/30 border-t-white rounded-full animate-spin" />
                  <span>Composing with Lyria 4...</span>
                </>
              ) : (
                <>
                  <Waves className="w-5 h-5" />
                  <span>Generate Full Track</span>
                </>
              )}
            </button>
          </div>
        </div>

        {/* Playback Area */}
        <div className="glass-panel min-h-[400px] flex flex-col items-center justify-center p-8 relative">
          {generatedAudio ? (
            <div className="w-full space-y-12">
              {/* Visualizer animation placeholder */}
              <div className="flex items-center justify-center gap-1.5 h-32">
                {[...Array(20)].map((_, i) => (
                  <motion.div
                    // biome-ignore lint/suspicious/noArrayIndexKey: decorative fixed-length bars, no data identity
                    key={i}
                    className="w-1.5 bg-gradient-to-t from-purple-500 to-pink-500 rounded-full"
                    animate={{
                      height: isPlaying ? [20, 80, 40, 100, 30] : 10,
                    }}
                    transition={{
                      repeat: Number.POSITIVE_INFINITY,
                      duration: 0.8,
                      delay: i * 0.05,
                      ease: 'easeInOut',
                    }}
                  />
                ))}
              </div>

              <div className="flex flex-col items-center gap-6">
                {/* biome-ignore lint/a11y/useMediaCaption: generated music has no caption track */}
                <audio
                  src={generatedAudio}
                  controls
                  className="w-full"
                  onPlay={() => setIsPlaying(true)}
                  onPause={() => setIsPlaying(false)}
                  onEnded={() => setIsPlaying(false)}
                />

                <a
                  href={generatedAudio}
                  download="lyria.mp3"
                  className="glass-button-secondary flex items-center gap-2"
                >
                  <Download className="w-4 h-4" />
                  Download MP3
                </a>
              </div>
            </div>
          ) : (
            <div className="text-center space-y-4 opacity-30">
              <Music className="w-16 h-16 mx-auto" />
              <p className="text-lg">Lyria 4 Composition Preview</p>
            </div>
          )}

          {isGenerating && (
            <div className="absolute inset-0 bg-slate-950/80 backdrop-blur-md flex items-center justify-center z-10 rounded-2xl">
              <div className="text-center space-y-4">
                <div className="w-16 h-16 border-4 border-purple-500/20 border-t-purple-500 rounded-full animate-spin mx-auto" />
                <p className="premium-gradient font-medium">Harmonizing tokens...</p>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default LyriaStudio;
