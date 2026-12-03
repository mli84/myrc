<!--
 * @Author         : midoll@midoll.ai
 * @Date           : 2026-11-23 10:54:32
 * @LastEditors    : Midoll
 * @LastEditTime   : 2026-12-03 10:50:59
 * @FilePath       : /omo.md
 * @Description    : 
 * 
-->
参考https://github.com/code-yeongyu/oh-my-openagent
https://github.com/code-yeongyu/oh-my-openagent/blob/dev/docs/guide/overview.md 使用下面的模型，给出合适的omo 5.x配置文件 

最新模型列表参考AI-Models.txt

响应速度从快到慢: 
agnes  > sensenova >  discovery > opencode > amd > nvidia 

provider或者模型支持输入图片参考AI-Models.txt

要求:  
- 格式使用: omo.jsonc
- 尽量使用所有的模型，即使就放在fallback中;  
- 尽量避免一个Provider出现在多个首选模型中; 
- 每个类型(agent)下的模型列表(model+fallback_models)，在保证合适的前提下，按照响应速度排序，速度越快越靠前; 
- 模型后面有(low/medium/high/max)的，表示该模型支持variant，依需要灵活利用这个 
- Agents按顺序需要覆盖: sisyphus metis prometheus atlas hephaestus oracle momus explore librarian multimodal-looker sisyphus-junior 
- Categories按顺序覆盖: visual-engineering artistry ultrabrain deep deep-high deep-low quick unspecified-high unspecified-low writing git general