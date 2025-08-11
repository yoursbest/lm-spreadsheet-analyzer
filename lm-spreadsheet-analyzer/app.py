#app.py
from flask import Flask, render_template, request, jsonify, session
import pandas as pd
import io
import csv
import json
import openai
import os
from functools import wraps
import time

app = Flask(__name__)
app.secret_key = 'your-secret-key-here'

# 全局变量存储数据
uploaded_data = {}

# 用于存储处理时间的装饰器
def timing_decorator(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        start_time = time.time()
        result = func(*args, **kwargs)
        end_time = time.time()
        print(f"{func.__name__} executed in {end_time - start_time:.2f} seconds")
        return result
    return wrapper

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/upload', methods=['POST'])
@timing_decorator
def upload_file():
    if 'file' not in request.files:
        return jsonify({'error': '未选择文件'}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': '未选择文件'}), 400
    
    try:
        # 检查文件大小（限制为10MB）
        file.seek(0, os.SEEK_END)
        file_length = file.tell()
        file.seek(0)
        
        if file_length > 10 * 1024 * 1024:  # 10MB
            return jsonify({'error': '文件大小超过限制（10MB）'}), 400
        
        if file.filename.endswith('.csv'):
            df = pd.read_csv(file)
        elif file.filename.endswith(('.xlsx', '.xls')):
            df = pd.read_excel(file)
        else:
            return jsonify({'error': '不支持的文件格式，请上传CSV或Excel文件'}), 400
        
        # 检查数据大小
        if len(df) > 10000:
            return jsonify({'error': '数据行数超过限制（10000行）'}), 400
        
        # 保存数据到会话
        session_id = request.remote_addr
        uploaded_data[session_id] = df
        
        # 转换为字典格式返回
        data_dict = df.to_dict('records')
        columns = df.columns.tolist()
        
        # 返回额外的统计信息
        return jsonify({
            'data': data_dict,
            'columns': columns,
            'rowCount': len(df),
            'columnCount': len(columns),
            'message': f'成功上传 {len(df)} 行数据，{len(columns)} 列'
        })
    except pd.errors.EmptyDataError:
        return jsonify({'error': '文件为空或格式不正确'}), 400
    except pd.errors.ParserError:
        return jsonify({'error': 'CSV文件解析失败，请检查文件格式'}), 400
    except Exception as e:
        return jsonify({'error': f'文件处理失败: {str(e)}'}), 500

@app.route('/filter', methods=['POST'])
@timing_decorator
def filter_data():
    try:
        data = request.get_json()
        session_id = request.remote_addr
        df = uploaded_data.get(session_id)
        
        if df is None:
            return jsonify({'error': '数据不存在，请重新上传文件'}), 400
        
        filters = data.get('filters', [])
        logic = data.get('logic', 'and')  # 默认为"与"关系
        
        if not filters:
            return jsonify({'error': '请设置筛选条件'}), 400
        
        # 应用筛选条件
        filtered_df = df.copy()
        
        if logic == 'or':
            # OR逻辑：满足任一条件的行都会被保留
            mask = pd.Series([False] * len(filtered_df), index=filtered_df.index)
            for filter_item in filters:
                column = filter_item['column']
                operator = filter_item['operator']  # 'contains' or 'not_contains'
                value = filter_item['value']
                
                if column not in df.columns:
                    continue
                    
                if operator == 'contains':
                    # 处理NaN值，将它们转换为字符串
                    mask = mask | filtered_df[column].astype(str).str.contains(value, na=False)
                elif operator == 'not_contains':
                    mask = mask | ~filtered_df[column].astype(str).str.contains(value, na=False)
            
            filtered_df = filtered_df[mask]
        else:
            # AND逻辑：必须满足所有条件
            for filter_item in filters:
                column = filter_item['column']
                operator = filter_item['operator']  # 'contains' or 'not_contains'
                value = filter_item['value']
                
                if column not in df.columns:
                    continue
                    
                if operator == 'contains':
                    # 处理NaN值，将它们转换为字符串
                    filtered_df = filtered_df[filtered_df[column].astype(str).str.contains(value, na=False)]
                elif operator == 'not_contains':
                    filtered_df = filtered_df[~filtered_df[column].astype(str).str.contains(value, na=False)]
        
        # 检查筛选结果
        if len(filtered_df) == 0:
            return jsonify({
                'data': [],
                'message': '未找到匹配的数据'
            })
        
        # 转换为字典格式返回
        data_dict = filtered_df.to_dict('records')
        return jsonify({
            'data': data_dict,
            'rowCount': len(filtered_df),
            'message': f'筛选完成，找到 {len(filtered_df)} 条记录'
        })
    except Exception as e:
        return jsonify({'error': f'筛选失败: {str(e)}'}), 500

@app.route('/analyze', methods=['POST'])
@timing_decorator
def analyze_data():
    try:
        data = request.get_json()
        markdown_table = data.get('markdown_table', '')
        prompt_template = data.get('prompt_template', '')
        api_config = data.get('api_config', {})
        
        # 验证输入
        if not markdown_table:
            return jsonify({'error': '请提供表格数据'}), 400
            
        if not api_config.get('api_key'):
            return jsonify({'error': '请提供API密钥'}), 400
        
        # 检查表格大小
        if len(markdown_table) > 50000:  # 限制50KB
            return jsonify({'error': '表格数据过大，请选择部分数据进行分析'}), 400
        
        # 替换提示模板中的占位符
        prompt = prompt_template.replace('{table}', markdown_table)
        
        # 检查提示长度
        if len(prompt) > 40000:  # 限制40KB
            return jsonify({'error': '提示内容过长，请简化提示或减少数据'}), 400
        
        # 配置OpenAI API
        client = openai.OpenAI(
            base_url=api_config.get('base_url', 'https://api.openai.com/v1'),
            api_key=api_config.get('api_key', '')
        )
        
        # 发送请求到AI
        response = client.chat.completions.create(
            model=api_config.get('model', 'gpt-3.5-turbo'),
            messages=[
                {"role": "user", "content": prompt}
            ],
            temperature=0.7,
            max_tokens=2000  # 限制输出长度
        )
        
        analysis_result = response.choices[0].message.content
        
        # 检查结果长度
        if len(analysis_result) > 10000:
            analysis_result = analysis_result[:10000] + "\n\n[结果已截断]"
        
        return jsonify({
            'analysis': analysis_result,
            'usage': {
                'prompt_tokens': response.usage.prompt_tokens if response.usage else 0,
                'completion_tokens': response.usage.completion_tokens if response.usage else 0
            }
        })
    except openai.AuthenticationError:
        return jsonify({'error': 'API密钥无效，请检查密钥是否正确'}), 401
    except openai.RateLimitError:
        return jsonify({'error': 'API调用频率超限，请稍后再试'}), 429
    except openai.APIConnectionError:
        return jsonify({'error': '无法连接到API服务，请检查网络连接'}), 500
    except Exception as e:
        return jsonify({'error': f'分析失败: {str(e)}'}), 500

if __name__ == '__main__':
    app.run(debug=True)