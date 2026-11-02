"""RAG 召回与重排回归测试：不连接数据库、不加载真实模型。"""

import importlib
import sys
import types
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1] / 'awesome_bot/plugins/db_storage'
PACKAGE = '_rerank_subject'
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT)]
sys.modules[PACKAGE] = package
config = types.SimpleNamespace(
    rag_top_k=10, rag_recall_limit=40, rag_rerank_enabled=True,
    rag_rerank_model_path=None, rag_rerank_batch_size=2, embedding_cpu_threads=1,
)


def stub(name, **attributes):
    module = types.ModuleType(f'{PACKAGE}.{name}')
    module.__dict__.update(attributes)
    sys.modules[module.__name__] = module
    return module


stub('chroma.connection', run=AsyncMock())
stub('chroma.embeddings', encode=Mock())
stub('mysql.connection', mysql_pool=Mock())
stub('redis.messages', get_recent_messages=AsyncMock())
with patch('nonebot.get_plugin_config', return_value=config):
    api = importlib.import_module(f'{PACKAGE}.api')
    reranking = importlib.import_module(f'{PACKAGE}.chroma.reranking')
    vectors = importlib.import_module(f'{PACKAGE}.chroma.messages')
Scope = importlib.import_module(f'{PACKAGE}.schemas').ConversationScope


def hit(identifier, content=None):
    return dict(id=identifier, message_id=-1000-identifier, user_id=str(identifier), text_content=content or f'消息{identifier}',
                time=identifier, direction='incoming')


def candidates(identifiers):
    return dict(ids=[[f'message:999:group:10:{i}' for i in identifiers]],
                metadatas=[[dict(record_type='message', message_record_id=str(i))
                           for i in identifiers]],
                documents=[[f'消息{i}' for i in identifiers]],
                distances=[[i / 100 for i in range(len(identifiers))]])


class RetrievalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.scope = Scope(self_id='999', message_type='group', conversation_id=10)
        self.search = AsyncMock(return_value=candidates([1, 2, 3]))
        self.sql = AsyncMock(side_effect=lambda *, scope, message_record_id: hit(message_record_id))
        self.rank = AsyncMock(side_effect=lambda query, items: list(reversed(items)))
        self.patches = [patch.object(api, 'search_messages', self.search),
                        patch.object(api, 'get_message_by_id_mysql', self.sql),
                        patch.object(api, 'rerank_messages', self.rank)]
        for item in self.patches:
            item.start()

    async def asyncTearDown(self):
        for item in reversed(self.patches):
            item.stop()

    async def test_overfetch_and_rerank_before_final_top_k(self):
        result = await api.search_chat_messages(self.scope, '问题', top_k=2)
        self.search.assert_awaited_once_with(scope=self.scope, query='问题', top_k=40)
        self.assertEqual(len(self.rank.await_args.args[1]), 3)
        self.assertEqual([row['message_record_id'] for row in result], [3, 2])
        self.assertEqual(result[0]['retrieval_rank'], 3)
        self.assertEqual(result[0]['vector_distance'], .02)
        self.assertEqual(result[0]['vector_id'], 'message:999:group:10:3')
        self.assertEqual(result[0]['source_table'], 'group_messages')
        self.assertEqual(result[0]['self_id'], '999')
        self.assertEqual(result[0]['conversation_id'], 10)
        self.assertEqual(result[0]['message_type'], 'group')
        self.assertEqual(result[0]['message_id'], -1003)
        self.assertEqual(len({item['trace_id'] for item in result}), 1)
        self.assertTrue(all(call.kwargs['scope'] == self.scope for call in self.sql.await_args_list))

    async def test_default_returns_ten(self):
        self.search.return_value = candidates(range(1, 16))
        result = await api.search_chat_messages(self.scope, '问题')
        self.assertEqual(len(result), 10)
        self.assertEqual([row['message_record_id'] for row in result], list(range(15, 5, -1)))

    async def test_missing_stale_and_duplicate_records_are_filtered_before_rerank(self):
        self.search.return_value = candidates([1, 2, 2, 3, 4])
        rows = {1: None, 2: hit(2), 3: hit(3, '已修改的正文'), 4: hit(4, ' 消息4 ')}
        self.sql.side_effect = lambda *, scope, message_record_id: rows[message_record_id]
        result = await api.search_chat_messages(self.scope, '问题')
        self.assertEqual([row['message_record_id'] for row in result], [4, 2])
        self.assertEqual(self.sql.await_count, 4)
        self.assertEqual([row['message_record_id'] for row in self.rank.await_args.args[1]], [2, 4])
        self.assertEqual(result[0]['content'], ' 消息4 ')

    async def test_private_source_uses_private_table(self):
        scope = Scope(self_id='888', message_type='private', conversation_id=20)
        self.search.return_value = candidates([1])
        self.search.return_value['ids'] = [['message:888:private:20:1']]
        result = await api.search_chat_messages(scope, '问题')
        self.assertEqual(result[0]['source_table'], 'private_messages')
        self.assertEqual(result[0]['self_id'], '888')
        self.assertEqual(result[0]['conversation_id'], 20)
        self.assertEqual(result[0]['message_type'], 'private')
        self.assertEqual(result[0]['vector_id'], 'message:888:private:20:1')

    async def test_trace_covers_recall_filters_and_final_order(self):
        self.search.return_value = candidates([1, 2, 2, 3, 4, 5])
        rows = {1: None, 2: hit(2), 3: hit(3, '修改过的正文'), 4: hit(4), 5: hit(5)}
        rows[4]['text_content'] = ''
        self.sql.side_effect = lambda *, scope, message_record_id: rows[message_record_id]
        with patch.object(api, 'logger') as log:
            result = await api.search_chat_messages(self.scope, '查询内容', top_k=1)
        trace_id = result[0]['trace_id']
        calls = log.debug.call_args_list + log.info.call_args_list
        self.assertTrue(all(call.args[1] == trace_id for call in calls))
        rendered = [call.args[0].format(*call.args[1:]) for call in calls]
        self.assertTrue(any('向量召回' in line and 'message:999:group:10:1' in line for line in rendered))
        for reason in ['可能已删除或撤回', '过滤重复记录', '正文与 MySQL 不一致', '原文没有文字']:
            self.assertTrue(any(reason in line for line in rendered))
        finals = [line for line in rendered if '最终第' in line]
        self.assertEqual(len(finals), 1)
        self.assertIn('record_id=5', finals[0])
        self.assertIn('qq_message_id=-1005', finals[0])
        self.assertTrue(any('召回 6 条，有效 2 条，返回 1 条' in line for line in rendered))
        with patch.object(api, 'logger'):
            another = await api.search_chat_messages(self.scope, '查询内容', top_k=1)
        self.assertNotEqual(trace_id, another[0]['trace_id'])

    async def test_disabled_or_failed_reranker_preserves_vector_order(self):
        with patch.object(config, 'rag_rerank_enabled', False):
            result = await api.search_chat_messages(self.scope, '问题', top_k=2)
        self.assertEqual([row['message_record_id'] for row in result], [1, 2])
        self.rank.assert_not_awaited()
        self.rank.side_effect = RuntimeError('local model unavailable')
        result = await api.search_chat_messages(self.scope, '问题', top_k=2)
        self.assertEqual([row['message_record_id'] for row in result], [1, 2])

    async def test_empty_candidates_do_not_load_model(self):
        self.search.return_value = candidates([])
        self.assertEqual(await api.search_chat_messages(self.scope, '问题'), [])
        self.rank.assert_not_awaited()

    async def test_explicit_top_k_validation_and_recall_lower_bound(self):
        for size in [0, 21, True]:
            with self.assertRaises(ValueError):
                await api.search_chat_messages(self.scope, '问题', top_k=size)
        self.search.assert_not_awaited()
        with patch.object(config, 'rag_recall_limit', 1):
            await api.search_chat_messages(self.scope, '问题', top_k=10)
        self.assertEqual(self.search.await_args.kwargs['top_k'], 10)


class VectorRecallTests(unittest.IsolatedAsyncioTestCase):
    async def test_filter_scope_type_and_recall_more_than_twenty(self):
        collection = Mock(count=Mock(return_value=30), query=Mock(return_value=candidates([1])))

        async def run(operation):
            return operation(collection)

        scope = Scope(self_id='999', message_type='private', conversation_id=7)
        with patch.object(vectors, 'run', run), patch.object(vectors, 'encode', return_value=[[1, 0]]) as encode:
            await vectors.search_messages(scope, ' 问题 ', top_k=40)
        encode.assert_called_once_with(['问题'], query=True)
        arguments = collection.query.call_args.kwargs
        self.assertEqual(arguments['n_results'], 30)
        self.assertEqual(arguments['where']['$and'], [
            {'record_type': 'message'}, {'self_id': '999'},
            {'message_type': 'private'}, {'conversation_id': '7'},
        ])

    async def test_empty_collection_skips_embedding(self):
        collection = Mock(count=Mock(return_value=0))

        async def run(operation):
            return operation(collection)

        scope = Scope(self_id='999', message_type='group', conversation_id=7)
        with patch.object(vectors, 'run', run), patch.object(vectors, 'encode') as encode:
            result = await vectors.search_messages(scope, '问题', top_k=40)
        self.assertEqual(result['metadatas'], [[]])
        encode.assert_not_called()
        collection.query.assert_not_called()


class RerankerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        def tokenize(first, second=None, **kwargs):
            if second is not None:
                return {'input_ids': 'paired inputs'}
            if isinstance(first, str):
                return {'input_ids': [0] * len(first)}
            return {'input_ids': [[0] * len(text) for text in first]}

        self.tokenizer = Mock(side_effect=tokenize)
        self.tokenizer.num_special_tokens_to_add.return_value = 4
        self.model = Mock()
        self.scores = self.model.return_value.logits.reshape.return_value.float.return_value.tolist
        torch = types.ModuleType('torch')
        torch.inference_mode = nullcontext
        self.patches = [patch.dict(sys.modules, {'torch': torch}),
                        patch.object(reranking, '_load_model', return_value=(self.model, self.tokenizer))]
        for item in self.patches:
            item.start()

    async def asyncTearDown(self):
        for item in reversed(self.patches):
            item.stop()

    async def test_scores_reorder_stably_without_modifying_original_content(self):
        rows = [dict(message_record_id=i, content='字' * size) for i, size in [(1, 20), (2, 600), (3, 20)]]
        self.scores.side_effect = [[-2.0, 3.0], [3.0]]
        result = await reranking.rerank_messages('问题', rows)
        self.assertEqual([item['message_record_id'] for item in result], [2, 3, 1])
        self.assertEqual(result[0]['content'], '字' * 600)
        self.assertTrue(result[0]['rerank_truncated'])
        self.assertFalse(result[-1]['rerank_truncated'])
        self.assertNotIn('rerank_score', rows[0])
        self.assertEqual(self.model.call_count, 2)
        paired = [call for call in self.tokenizer.call_args_list if len(call.args) == 2]
        self.assertTrue(all(call.kwargs['truncation'] == 'only_second' for call in paired))

    async def test_invalid_scores_are_rejected(self):
        for scores in [[float('nan')], [float('inf')], []]:
            self.scores.return_value = scores
            with self.assertRaises(ValueError):
                await reranking.rerank_messages('问题', [{'content': '消息'}])

    async def test_long_query_and_empty_results(self):
        with self.assertRaises(ValueError):
            await reranking.rerank_messages('问' * 510, [{'content': '消息'}])
        self.model.assert_not_called()
        self.assertEqual(await reranking.rerank_messages('问题', []), [])


if __name__ == '__main__':
    unittest.main()
