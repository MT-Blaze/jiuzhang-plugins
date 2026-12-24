【可选扩展段（可组合拼在整卷提取提示词之后；默认不启用）】
当前两步方案默认把「难度 + 模块」放在 ``whole_extract.md``，把「知识点」放在独立
``whole_knowledge.md``（按题干/解析裁剪出每题少量候选后再问模型），不把全量知识点
词表塞进提取块。只有下次需要把额外元数据并回提取块时才启用本段，并在每条
question 上按需追加字段：
- "difficulty":"L1"|"L2"|"L3"|"L4"|"L5"
- "module_code":"只能从输入 module_candidates 的 code 里选；不合适留空串"
- "knowledge_points":["只能从输入 knowledge_candidates 里选 1–3 个，不要凑数"]
注意：knowledge_candidates 必须按题干/解析相关度预先裁剪（每块不超过 30 个），
绝不把全量词表塞进同一块提示词。
