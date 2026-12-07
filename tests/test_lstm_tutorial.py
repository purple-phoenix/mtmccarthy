import builtins
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


def test_lstm_tutorial_passes_both_callbacks_to_model_fit():
    article = Path(__file__).resolve().parents[1] / 'content/blog/time-series-prediction-with-lstm.md'
    blocks = re.findall(r'^```python\n(.*?)^```$', article.read_text(encoding='utf-8'),
                        re.MULTILINE | re.DOTALL)
    example = next(block for block in blocks if 'class PricePredictor:' in block)

    # Include the snippet's imports while keeping the site tests independent of TensorFlow.
    early_stopping = Mock()
    reduce_lr = Mock()
    dependencies = {
        'numpy': Mock(),
        'pandas': Mock(),
        'tensorflow.keras.models': Mock(),
        'tensorflow.keras.layers': Mock(),
        'tensorflow.keras.callbacks': SimpleNamespace(EarlyStopping=early_stopping,
                                                     ReduceLROnPlateau=reduce_lr),
        'sklearn.preprocessing': SimpleNamespace(MinMaxScaler=Mock()),
    }
    example_builtins = dict(vars(builtins), __import__=lambda name, *args: dependencies[name])
    namespace = {'__builtins__': example_builtins}
    exec(compile(example, str(article), 'exec'), namespace)

    predictor = namespace['PricePredictor']()
    predictor.model = Mock()
    predictor.train('X_train', 'y_train', 'X_val', 'y_val')

    kwargs = predictor.model.fit.call_args.kwargs
    assert kwargs['validation_data'] == ('X_val', 'y_val')
    assert kwargs['callbacks'] == [early_stopping.return_value, reduce_lr.return_value]
