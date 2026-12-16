import { motion } from 'framer-motion';
import { CaseSensitive, Download, Image, Sparkles } from 'lucide-react';
import React, { useState } from 'react';
import { toast } from 'sonner';

import { authedPost } from '../services/authedPost';

const ImageStudio = () => {
  const [prompt, setPrompt] = useState('');
  const [textInImage, setTextInImage] = useState('');
  const [isGenerating, setIsGenerating] = useState(false);
  const [resultImage, setResultImage] = useState(null);
  const [aspectRatio, setAspectRatio] = useState('1:1');
  const [imageSize, setImageSize] = useState('1K');

  const handleGenerate = async () => {
    if (!prompt.trim()) return;
    setIsGenerating(true);

    try {
      const text = textInImage.trim();
      const data = await authedPost('/api/v1/image/generate', {
        prompt: text ? `${prompt}\n\nRender this exact text in the image: "${text}"` : prompt,
        aspect_ratio: aspectRatio,
        image_size: imageSize,
      });
      setResultImage(data.images[0].url);
      toast.success('Image ready');
    } catch (error) {
      toast.error(`Image generation failed: ${error.message}`);
    } finally {
      setIsGenerating(false);
    }
  };

  return (
    <div className="max-w-6xl mx-auto space-y-8">
      {/* Hero Section */}
      <div className="flex flex-col md:flex-row md:items-end justify-between gap-4">
        <div>
          <h1 className="text-4xl font-bold premium-gradient">Nano Banana 3 Studio</h1>
          <p className="text-slate-400 mt-2">Generate images up to 4K with exact text rendering</p>
        </div>
        <div className="flex bg-white/5 p-1 rounded-xl border border-white/10">
          {['1:1', '16:9', '9:16'].map((ratio) => (
            <button
              type="button"
              key={ratio}
              onClick={() => setAspectRatio(ratio)}
              className={`px-4 py-1.5 rounded-lg text-sm transition-all ${
                aspectRatio === ratio ? 'bg-purple-600 text-white shadow-lg' : 'text-slate-400 hover:text-white'
              }`}
            >
              {ratio}
            </button>
          ))}
        </div>
      </div>

      <div className="grid lg:grid-cols-2 gap-8">
        {/* Control Panel */}
        <div className="space-y-6">
          <div className="glass-panel p-6 space-y-6">
            <div className="space-y-2">
              <label className="text-sm font-medium text-slate-300 flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-purple-400" />
                Visual Prompt
              </label>
              <textarea
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                placeholder="Describe the scene in high detail..."
                className="glass-input w-full min-h-[120px] resize-none"
              />
            </div>

            <div className="space-y-2">
              <label className="text-sm font-medium text-slate-300 flex items-center gap-2">
                <CaseSensitive className="w-4 h-4 text-pink-400" />
                Text Rendering (Precise)
              </label>
              <input
                type="text"
                value={textInImage}
                onChange={(e) => setTextInImage(e.target.value)}
                placeholder="Exact text to appear in the image..."
                className="glass-input w-full"
              />
            </div>

            <label className="block space-y-2 text-sm font-medium text-slate-300">
              <span>Size</span>
              <select value={imageSize} onChange={(e) => setImageSize(e.target.value)} className="glass-input w-full">
                <option value="1K">1K (about $0.03)</option>
                <option value="2K">2K (about $0.05)</option>
                <option value="4K">4K (about $0.11)</option>
              </select>
            </label>

            <div className="pt-4">
              <button
                type="button"
                onClick={handleGenerate}
                disabled={isGenerating || !prompt}
                className="glass-button-primary w-full py-4 flex items-center justify-center gap-2"
              >
                {isGenerating ? (
                  <>
                    <div className="w-5 h-5 border-2 border-white/30 border-t-white rounded-full animate-spin" />
                    <span>Synthesizing...</span>
                  </>
                ) : (
                  <>
                    <Image className="w-5 h-5" />
                    <span>Generate Masterpiece</span>
                  </>
                )}
              </button>
            </div>
          </div>

          {/* Quick Features */}
          <div className="grid grid-cols-2 gap-4">
            <div className="glass-card p-4 flex items-center gap-3">
              <div className="p-2 bg-blue-500/20 rounded-lg">
                <CaseSensitive className="w-5 h-5 text-blue-400" />
              </div>
              <span className="text-xs text-slate-300">Exact Text Rendering</span>
            </div>
            <div className="glass-card p-4 flex items-center gap-3">
              <div className="p-2 bg-green-500/20 rounded-lg">
                <Sparkles className="w-5 h-5 text-green-400" />
              </div>
              <span className="text-xs text-slate-300">1K to 4K Output</span>
            </div>
          </div>
        </div>

        {/* Preview Area */}
        <div className="glass-panel min-h-[500px] flex flex-col items-center justify-center p-4 relative group">
          {resultImage ? (
            <motion.div
              initial={{ opacity: 0, scale: 0.95 }}
              animate={{ opacity: 1, scale: 1 }}
              className="w-full h-full"
            >
              <img src={resultImage} alt="Generated result" className="w-full h-full object-contain rounded-xl" />
              <div className="absolute top-4 right-4 opacity-0 group-hover:opacity-100 transition-opacity">
                <a
                  href={resultImage}
                  download="veogen-image.png"
                  className="glass-button-secondary !p-2 block"
                  aria-label="Download image"
                >
                  <Download className="w-5 h-5" />
                </a>
              </div>
            </motion.div>
          ) : (
            <div className="text-center space-y-4 opacity-30">
              <Image className="w-16 h-16 mx-auto" />
              <p>Your creation will appear here</p>
            </div>
          )}

          {isGenerating && (
            <div className="absolute inset-0 bg-slate-950/60 backdrop-blur-sm rounded-2xl flex items-center justify-center">
              <div className="text-center">
                <div className="w-12 h-12 border-4 border-purple-500/20 border-t-purple-500 rounded-full animate-spin mx-auto mb-4" />
                <p className="premium-gradient font-medium animate-pulse">Nano Banana 3 is imagining...</p>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default ImageStudio;
