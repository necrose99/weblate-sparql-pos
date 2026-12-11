use anyhow::{Context, Result};
use candle_core::{DType, Device, Tensor};
use candle_nn::VarBuilder;
use candle_transformers::models::bert::{BertForTokenClassification, Config};
use hf_hub::{api::sync::Api, Repo, RepoType};
use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;
use serde::Deserialize;
use std::collections::HashMap;
use std::sync::OnceLock;
use tokenizers::Tokenizer;
use whatlang::detect;

/// Holds the loaded BERT POS model, tokenizer, and id2label mapping in worker memory.
struct PosPipeline {
    model: BertForTokenClassification,
    tokenizer: Tokenizer,
    id2label: HashMap<usize, String>,
    device: Device,
}

#[derive(Deserialize)]
struct HfConfigJson {
    id2label: Option<HashMap<String, String>>,
}

static PIPELINE: OnceLock<PosPipeline> = OnceLock::new();

fn load_pipeline(model_id: &str) -> Result<PosPipeline> {
    let device = Device::Cpu;
    let api = Api::new().context("Failed to initialize Hugging Face Hub API")?;
    let repo = api.repo(Repo::new(model_id.to_string(), RepoType::Model));

    let config_path = repo.get("config.json").context("Missing config.json")?;
    let tokenizer_path = repo
        .get("tokenizer.json")
        .context("Missing tokenizer.json")?;
    let weights_path = repo
        .get("model.safetensors")
        .context("Missing model.safetensors")?;

    let config_str = std::fs::read_to_string(&config_path)?;
    let mut config: Config = serde_json::from_str(&config_str)?;

    // Extract id2label mapping (e.g., {"0": "NOUN", "1": "VERB", ...})
    let raw_cfg: HfConfigJson = serde_json::from_str(&config_str)?;
    let mut id2label = HashMap::new();
    if let Some(map) = raw_cfg.id2label {
        for (k, v) in map {
            if let Ok(idx) = k.parse::<usize>() {
                id2label.insert(idx, v);
            }
        }
    }
    config.id2label = Some(id2label.clone());

    let tokenizer = Tokenizer::from_file(&tokenizer_path)
        .map_err(|e| anyhow::anyhow!("Failed to load tokenizer: {e}"))?;

    let vb = unsafe {
        VarBuilder::from_mmaped_safetensors(&[weights_path], DType::F32, &device)
            .context("Failed to memory-map model.safetensors")?
    };

    let model = BertForTokenClassification::load(vb, &config)
        .context("Failed to load BertForTokenClassification weights")?;

    Ok(PosPipeline {
        model,
        tokenizer,
        id2label,
        device,
    })
}

fn get_or_init_pipeline(model_id: &str) -> Result<&'static PosPipeline> {
    if let Some(p) = PIPELINE.get() {
        return Ok(p);
    }
    let loaded = load_pipeline(model_id)?;
    Ok(PIPELINE.get_or_init(|| loaded))
}

#[pyclass(get_all)]
#[derive(Clone)]
pub struct TokenPos {
    pub word: String,
    pub pos: String,
    pub score: f32,
}

#[pyclass(get_all)]
#[derive(Clone)]
pub struct SegmentAnalysis {
    pub detected_lang: Option<String>,
    pub lang_confidence: f64,
    pub tokens: Vec<TokenPos>,
}

fn run_inference(text: &str, model_id: &str) -> Result<SegmentAnalysis> {
    // 1. Fast language check via whatlang
    let (detected_lang, lang_confidence) = match detect(text) {
        Some(info) => (Some(info.lang().code().to_string()), info.confidence()),
        None => (None, 0.0),
    };

    if text.trim().is_empty() {
        return Ok(SegmentAnalysis {
            detected_lang,
            lang_confidence,
            tokens: Vec::new(),
        });
    }

    // 2. Run pure-Rust Candle token classification
    let pipe = get_or_init_pipeline(model_id)?;
    let encoding = pipe
        .tokenizer
        .encode(text, true)
        .map_err(|e| anyhow::anyhow!("Tokenization failed: {e}"))?;

    let ids = encoding.get_ids();
    let type_ids = encoding.get_type_ids();
    let mask = encoding.get_attention_mask();
    let subwords = encoding.get_tokens();

    let input_ids = Tensor::new(ids, &pipe.device)?.unsqueeze(0)?;
    let token_type_ids = Tensor::new(type_ids, &pipe.device)?.unsqueeze(0)?;
    let attention_mask = Tensor::new(mask, &pipe.device)?.unsqueeze(0)?;

    // Forward pass -> [1, seq_len, num_labels]
    let logits = pipe
        .model
        .forward(&input_ids, &token_type_ids, Some(&attention_mask))?;
    let probs = candle_nn::ops::softmax(&logits, candle_core::D::Minus1)?.squeeze(0)?;

    let probs_vec: Vec<Vec<f32>> = probs.to_vec2()?;
    let mut merged_tokens: Vec<TokenPos> = Vec::new();

    for (idx, subword) in subwords.iter().enumerate() {
        // Skip BERT special tokens
        if subword == "[CLS]" || subword == "[SEP]" || subword == "[PAD]" {
            continue;
        }

        let row = &probs_vec[idx];
        let (best_id, &best_score) = row
            .iter()
            .enumerate()
            .max_by(|(_, a), (_, b)| a.total_cmp(b))
            .unwrap_or((0, &0.0));

        let label = pipe
            .id2label
            .get(&best_id)
            .cloned()
            .unwrap_or_else(|| "X".to_string());

        // Reconstruct WordPiece subwords (e.g., "trans" + "##lat" + "##ion" -> "translation")
        if let Some(stripped) = subword.strip_prefix("##") {
            if let Some(last) = merged_tokens.last_mut() {
                last.word.push_str(stripped);
                continue;
            }
        }

        merged_tokens.push(TokenPos {
            word: subword.clone(),
            pos: label,
            score: best_score,
        });
    }

    Ok(SegmentAnalysis {
        detected_lang,
        lang_confidence,
        tokens: merged_tokens,
    })
}

/// Analyze a translation segment: detects language and extracts word-level POS tags.
/// Releases the Python GIL during Rust tensor inference.
#[pyfunction]
#[pyo3(signature = (text, model_id = "vblagoje/bert-english-uncased-finetuned-pos"))]
fn analyze_segment(py: Python<'_>, text: String, model_id: &str) -> PyResult<SegmentAnalysis> {
    let model_name = model_id.to_string();
    py.allow_threads(move || run_inference(&text, &model_name))
        .map_err(|e| PyRuntimeError::new_err(format!("{e:#}")))
}

#[pymodule]
fn _rust_nlp(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<TokenPos>()?;
    m.add_class::<SegmentAnalysis>()?;
    m.add_function(wrap_pyfunction!(analyze_segment, m)?)?;
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_empty_segment_skips_model_load() {
        let res = run_inference("   ", "nonexistent/model").expect("Should handle whitespace");
        assert!(res.tokens.is_empty());
        assert!(res.detected_lang.is_none());
    }

    #[test]
    fn test_whatlang_detection_in_rust() {
        let info = whatlang::detect("Bonjour tout le monde, comment ça va ?").unwrap();
        assert_eq!(info.lang().code(), "fra");
        assert!(info.confidence() > 0.8);
    }
}
