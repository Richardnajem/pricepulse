#!/usr/bin/env python3
"""Test El Grocer API responses."""
import sys
import asyncio
import json

sys.stdout.reconfigure(encoding='utf-8')

async def main():
    from playwright.async_api import async_playwright
    
    async with async_playwright() as p:
        browser = await p.chromium.launch(channel='chrome', headless=True, args=['--disable-blink-features=AutomationControlled', '--no-sandbox'])
        context = await browser.new_context(
            user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
            viewport={'width': 1280, 'height': 900},
            locale='en-AE',
            timezone_id='Asia/Dubai',
            geolocation={'latitude': 24.3508, 'longitude': 54.4777},
            permissions=['geolocation'],
            ignore_https_errors=True,
        )
        page = await context.new_page()
        api_data = []
        
        async def handle_response(response):
            try:
                ct = response.headers.get('content-type', '')
                if response.status == 200 and 'json' in ct:
                    if 'elgrocer.com' in response.url or 'core.elgrocer.com' in response.url:
                        data = await response.json()
                        if data:
                            api_data.append({'url': response.url, 'data': data})
            except:
                pass
        
        page.on('response', handle_response)
        await page.goto('https://elgrocer.com/#/search?q=chicken', timeout=40000)
        await asyncio.sleep(15)
        
        print(f'API responses captured: {len(api_data)}')
        for i, resp in enumerate(api_data):
            url = resp['url']
            data = resp['data']
            print(f'\n--- Response {i+1} ---')
            print(f'URL: {url[:100]}')
            if isinstance(data, dict):
                print(f'Keys: {list(data.keys())[:15]}')
                # Check for product-like data
                for key in ['items', 'products', 'results', 'data', 'hits']:
                    if key in data and isinstance(data[key], list):
                        items = data[key]
                        print(f'  {key}: {len(items)} items')
                        if items:
                            first = items[0]
                            if isinstance(first, dict):
                                print(f'    First item keys: {list(first.keys())[:10]}')
                                if 'name' in first or 'title' in first:
                                    print(f'    Name: {first.get("name", first.get("title", "N/A"))[:50]}')
            elif isinstance(data, list):
                print(f'List of {len(data)} items')
                if data:
                    first = data[0]
                    if isinstance(first, dict):
                        print(f'  First item keys: {list(first.keys())[:10]}')
        
        await browser.close()

asyncio.run(main())
